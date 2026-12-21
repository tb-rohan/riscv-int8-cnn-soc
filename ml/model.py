"""Hardware-compatible CompactCNN matching the RTL INT8 CNN accelerator.

Topology (exact match to baseline `vectors/smoke/layer_configs.json`):
  1. Conv1: 1 -> 8, 3x3, stride=1, pad=1, ReLU  (28x28x8)
  2. Pool1: MaxPool2d 2x2, stride=2             (14x14x8)
  3. Conv2: 8 -> 8, 3x3, stride=1, pad=1, ReLU  (14x14x8)
  4. Pool2: MaxPool2d 2x2, stride=2             (7x7x8 = 392)
  5. FC:    392 -> 10                           (10 class logits)

Training-only options (zero inference overhead / 100% hardware compatible):
  - BatchNorm2d after Conv1/Conv2, algebraically folded into Conv weights/biases
    before quantization and export.
  - Dropout before FC.
  - Note on flattening layout: RTL stores feature maps in HWC order
    ([H, W, C], channels innermost), so `deploy_model` flattens x.permute(0,2,3,1)
    to keep FC weight order identical to RTL!
"""

from __future__ import annotations

import copy
from typing import Tuple

import torch
import torch.nn as nn
import torch.nn.functional as F


class CompactCNN(nn.Module):
    """Exact accelerator-compatible CNN with optional foldable BatchNorm & Dropout."""

    def __init__(self, use_bn: bool = True, dropout_p: float = 0.15) -> None:
        super().__init__()
        self.use_bn = use_bn
        self.conv1 = nn.Conv2d(1, 8, kernel_size=3, stride=1, padding=1, bias=not use_bn)
        self.bn1 = nn.BatchNorm2d(8) if use_bn else nn.Identity()
        self.pool1 = nn.MaxPool2d(kernel_size=2, stride=2)
        self.conv2 = nn.Conv2d(8, 8, kernel_size=3, stride=1, padding=1, bias=not use_bn)
        self.bn2 = nn.BatchNorm2d(8) if use_bn else nn.Identity()
        self.pool2 = nn.MaxPool2d(kernel_size=2, stride=2)
        self.drop = nn.Dropout(p=dropout_p) if dropout_p > 0.0 else nn.Identity()
        self.fc = nn.Linear(7 * 7 * 8, 10, bias=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = F.relu(self.bn1(self.conv1(x)))
        x = self.pool1(x)
        x = F.relu(self.bn2(self.conv2(x)))
        x = self.pool2(x)
        # HWC flatten to align with RTL memory layout [y, x, c]
        x = x.permute(0, 2, 3, 1).contiguous().view(x.size(0), -1)
        x = self.drop(x)
        return self.fc(x)

    def forward_with_acts(self, x: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Return (act_conv1_relu, act_conv2_relu, logits) for PTQ calibration."""
        a1 = F.relu(self.bn1(self.conv1(x)))
        p1 = self.pool1(a1)
        a2 = F.relu(self.bn2(self.conv2(p1)))
        p2 = self.pool2(a2)
        flat = p2.permute(0, 2, 3, 1).contiguous().view(x.size(0), -1)
        logits = self.fc(flat)
        return a1, a2, logits


def fold_conv_bn(conv: nn.Conv2d, bn: nn.Module) -> nn.Conv2d:
    """Fold Conv2d + BatchNorm2d into a single biased Conv2d (exact math)."""
    folded = nn.Conv2d(
        conv.in_channels,
        conv.out_channels,
        kernel_size=conv.kernel_size,
        stride=conv.stride,
        padding=conv.padding,
        bias=True,
    )
    if isinstance(bn, nn.Identity):
        folded.weight.data.copy_(conv.weight.data)
        if conv.bias is not None:
            folded.bias.data.copy_(conv.bias.data)
        else:
            folded.bias.data.zero_()
        return folded

    assert isinstance(bn, nn.BatchNorm2d)
    w = conv.weight.detach()
    b = conv.bias.detach() if conv.bias is not None else torch.zeros(conv.out_channels, device=w.device)
    mean = bn.running_mean.detach()
    var = bn.running_var.detach()
    gamma = bn.weight.detach()
    beta = bn.bias.detach()
    inv_std = torch.rsqrt(var + bn.eps)
    scale = gamma * inv_std

    folded.weight.data.copy_(w * scale.view(-1, 1, 1, 1))
    folded.bias.data.copy_((b - mean) * scale + beta)
    return folded


def export_folded_model(model: CompactCNN) -> CompactCNN:
    """Return a clean eval-mode CompactCNN with BN folded and Dropout removed."""
    m_src = copy.deepcopy(model).cpu().eval()
    m_out = CompactCNN(use_bn=False, dropout_p=0.0)
    m_out.conv1 = fold_conv_bn(m_src.conv1, m_src.bn1)
    m_out.conv2 = fold_conv_bn(m_src.conv2, m_src.bn2)
    m_out.fc.weight.data.copy_(m_src.fc.weight.data)
    m_out.fc.bias.data.copy_(m_src.fc.bias.data)
    m_out.eval()
    return m_out


class FakeQuantSTE(torch.autograd.Function):
    """Symmetric INT8 fake quantization with straight-through estimator."""

    @staticmethod
    def forward(ctx, x: torch.Tensor, scale: float) -> torch.Tensor:
        if scale <= 0.0:
            return x
        q = torch.clamp(torch.round(x / scale), -128.0, 127.0)
        return q * scale

    @staticmethod
    def backward(ctx, grad_output: torch.Tensor):
        return grad_output, None


def fake_quant_sym(x: torch.Tensor, scale: float) -> torch.Tensor:
    return FakeQuantSTE.apply(x, scale)


class CompactCNNQAT(nn.Module):
    """Fake-quantized wrapper around folded CompactCNN for QAT fine-tuning."""

    def __init__(self, folded: CompactCNN, act_scales: Tuple[float, float, float]) -> None:
        super().__init__()
        self.conv1 = copy.deepcopy(folded.conv1)
        self.conv2 = copy.deepcopy(folded.conv2)
        self.fc = copy.deepcopy(folded.fc)
        self.pool1 = nn.MaxPool2d(2, 2)
        self.pool2 = nn.MaxPool2d(2, 2)
        self.input_scale = 1.0 / 127.0
        self.s0, self.s1, self.s2 = act_scales

    @staticmethod
    def _q_weight(w: torch.Tensor) -> torch.Tensor:
        max_abs = float(w.detach().abs().max().item())
        scale = max(max_abs / 127.0, 1e-8)
        return fake_quant_sym(w, scale)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        xq = fake_quant_sym(x, self.input_scale)
        w1 = self._q_weight(self.conv1.weight)
        a1 = F.relu(F.conv2d(xq, w1, self.conv1.bias, stride=1, padding=1))
        a1q = fake_quant_sym(a1, self.s0)
        p1 = self.pool1(a1q)

        w2 = self._q_weight(self.conv2.weight)
        a2 = F.relu(F.conv2d(p1, w2, self.conv2.bias, stride=1, padding=1))
        a2q = fake_quant_sym(a2, self.s1)
        p2 = self.pool2(a2q)

        flat = p2.permute(0, 2, 3, 1).contiguous().view(x.size(0), -1)
        wf = self._q_weight(self.fc.weight)
        logits = F.linear(flat, wf, self.fc.bias)
        return logits

    def to_folded(self) -> CompactCNN:
        out = CompactCNN(use_bn=False, dropout_p=0.0)
        out.conv1.load_state_dict(self.conv1.state_dict())
        out.conv2.load_state_dict(self.conv2.state_dict())
        out.fc.load_state_dict(self.fc.state_dict())
        out.eval()
        return out
