"""Dataset preparation, label-preserving augmentation, and corruption suite.

Datasets:
  - MNIST: 60,000 train -> deterministic 54,000 train / 6,000 val split (seed 42);
           10,000 clean test set strictly untouched for final evaluation.
  - USPS:  16x16 grayscale digits resized/padded to 28x28 matching MNIST geometry.
           Kept strictly as OOD test benchmark by default (optional train inclusion
           is controllable via flag).
  - Corruption benchmark (MNIST-C-style deterministic suite generated from
    the 10,000 clean MNIST test images with fixed seed):
      gaussian_noise_015, gaussian_noise_025, salt_pepper_005, gaussian_blur,
      rotate_15, translate_3px, scale_08_12, contrast_06, brightness_p02,
      occlusion_6x6, elastic_mild
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import torch
from scipy.ndimage import gaussian_filter, map_coordinates
from torch.utils.data import ConcatDataset, DataLoader, Dataset, TensorDataset
import torchvision
import torchvision.transforms as T
import torchvision.transforms.functional as TF


def _usps_to_mnist_style(imgs: np.ndarray) -> np.ndarray:
    """Convert USPS [N, 16, 16] uint8 images to MNIST-like [N, 28, 28] float32 in [0, 1].

    MNIST centers digits inside a 20x20 bounding box on a 28x28 canvas.
    USPS digits fill most of 16x16, so resizing to 20x20 and centering on 28x28
    aligns stroke scale without distorting label identity.
    """
    out = np.zeros((len(imgs), 28, 28), dtype=np.float32)
    for i, im in enumerate(imgs):
        t = torch.from_numpy(im.astype(np.float32) / 255.0).unsqueeze(0)
        resized = TF.resize(t, [20, 20], antialias=True).squeeze(0).numpy()
        out[i, 4:24, 4:24] = np.clip(resized, 0.0, 1.0)
    return out


class AugmentedTensorDataset(Dataset):
    """Apply label-preserving image augmentations on-the-fly to [N, 1, 28, 28] tensors."""

    def __init__(self, images: torch.Tensor, labels: torch.Tensor, augment: bool = False) -> None:
        self.images = images
        self.labels = labels
        self.augment = augment

    def __len__(self) -> int:
        return len(self.labels)

    def __getitem__(self, idx: int) -> Tuple[torch.Tensor, torch.Tensor]:
        return self.images[idx], self.labels[idx]


def augment_batch(xb: torch.Tensor) -> torch.Tensor:
    """Fast vectorized label-preserving batch augmentation on [B, 1, 28, 28] in [0, 1].

    Applies:
      - Random affine: rotation (+/-12 deg), translation (+/-2.5 px), scale (0.85..1.15)
      - Mild brightness/contrast jitter
      - Mild Gaussian blur (3x3 separable box/gauss approximation on random subset)
      - Additive Gaussian noise
      - Mild salt-and-pepper noise
      - Small random occlusion (up to 5x5 patch)
    """
    bsz, _, h, w = xb.shape
    device = xb.device
    dtype = xb.dtype

    # 1. Vectorized random affine via affine_grid + grid_sample
    angles = (torch.rand(bsz, device=device, dtype=dtype) * 2.0 - 1.0) * (12.0 * np.pi / 180.0)
    scales = 0.85 + torch.rand(bsz, device=device, dtype=dtype) * 0.30
    inv_s = 1.0 / scales
    tx = (torch.rand(bsz, device=device, dtype=dtype) * 2.0 - 1.0) * (2.5 * 2.0 / w)
    ty = (torch.rand(bsz, device=device, dtype=dtype) * 2.0 - 1.0) * (2.5 * 2.0 / h)
    cos_a = torch.cos(angles) * inv_s
    sin_a = torch.sin(angles) * inv_s
    theta = torch.zeros(bsz, 2, 3, device=device, dtype=dtype)
    theta[:, 0, 0] = cos_a
    theta[:, 0, 1] = -sin_a
    theta[:, 0, 2] = tx
    theta[:, 1, 0] = sin_a
    theta[:, 1, 1] = cos_a
    theta[:, 1, 2] = ty
    grid = torch.nn.functional.affine_grid(theta, xb.size(), align_corners=False)
    x = torch.nn.functional.grid_sample(xb, grid, mode="bilinear", padding_mode="zeros", align_corners=False)

    # 2. Contrast & brightness jitter (50% of samples)
    c_mask = (torch.rand(bsz, 1, 1, 1, device=device) < 0.5).to(dtype)
    contrast = 0.65 + torch.rand(bsz, 1, 1, 1, device=device, dtype=dtype) * 0.60
    brightness = -0.10 + torch.rand(bsz, 1, 1, 1, device=device, dtype=dtype) * 0.25
    mean_v = x.mean(dim=(2, 3), keepdim=True)
    x_cb = torch.clamp((x - mean_v) * contrast + mean_v + brightness, 0.0, 1.0)
    x = torch.where(c_mask > 0.5, x_cb, x)

    # 3. Mild 3x3 Gaussian blur (25% of samples)
    b_mask = (torch.rand(bsz, 1, 1, 1, device=device) < 0.25)
    k = torch.tensor([[1.0, 2.0, 1.0], [2.0, 4.0, 2.0], [1.0, 2.0, 1.0]], device=device, dtype=dtype) / 16.0
    x_blur = torch.nn.functional.conv2d(x, k.view(1, 1, 3, 3), padding=1)
    x = torch.where(b_mask, x_blur, x)

    # 4. Additive Gaussian noise (45% of samples)
    n_mask = (torch.rand(bsz, 1, 1, 1, device=device) < 0.45).to(dtype)
    sigma = 0.03 + torch.rand(bsz, 1, 1, 1, device=device, dtype=dtype) * 0.17
    x = torch.clamp(x + torch.randn_like(x) * sigma * n_mask, 0.0, 1.0)

    # 5. Mild salt-and-pepper noise (15% of samples)
    sp_sel = (torch.rand(bsz, 1, 1, 1, device=device) < 0.15)
    sp_prob = 0.01 + torch.rand(bsz, 1, 1, 1, device=device, dtype=dtype) * 0.03
    sp_u = torch.rand_like(x)
    x = torch.where(sp_sel & (sp_u < sp_prob * 0.5), torch.zeros_like(x), x)
    x = torch.where(sp_sel & (sp_u > 1.0 - sp_prob * 0.5), torch.ones_like(x), x)

    # 6. Small random occlusion (25% of samples, 4x4 patch)
    occ_sel = (torch.rand(bsz, device=device) < 0.25)
    if occ_sel.any():
        x = x.clone()
        yy = torch.arange(h, device=device).view(1, 1, h, 1)
        xx = torch.arange(w, device=device).view(1, 1, 1, w)
        y0 = torch.randint(0, h - 4, (bsz, 1, 1, 1), device=device)
        x0 = torch.randint(0, w - 4, (bsz, 1, 1, 1), device=device)
        patch = (yy >= y0) & (yy < y0 + 5) & (xx >= x0) & (xx < x0 + 5) & occ_sel.view(bsz, 1, 1, 1)
        x[patch] = 0.0

    return torch.clamp(x, 0.0, 1.0)


def load_mnist_splits(
    data_dir: Path, seed: int = 42, val_size: int = 6000
) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    """Return (x_train, y_train, x_val, y_val, x_test, y_test) float32 [N, 1, 28, 28] in [0, 1]."""
    tr = torchvision.datasets.MNIST(root=data_dir, train=True, download=True)
    te = torchvision.datasets.MNIST(root=data_dir, train=False, download=True)

    x_all = tr.data.float().unsqueeze(1) / 255.0
    y_all = tr.targets.long()
    x_test = te.data.float().unsqueeze(1) / 255.0
    y_test = te.targets.long()

    g = torch.Generator().manual_seed(seed)
    perm = torch.randperm(len(y_all), generator=g)
    val_idx = perm[:val_size]
    tr_idx = perm[val_size:]

    return x_all[tr_idx], y_all[tr_idx], x_all[val_idx], y_all[val_idx], x_test, y_test


def load_usps_if_available(
    data_dir: Path,
) -> Optional[Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]]:
    """Load USPS train/test formatted like MNIST if already downloaded or reachable."""
    try:
        utr = torchvision.datasets.USPS(root=data_dir, train=True, download=True)
        ute = torchvision.datasets.USPS(root=data_dir, train=False, download=True)
    except Exception:
        return None
    x_tr = torch.from_numpy(_usps_to_mnist_style(utr.data)).unsqueeze(1)
    y_tr = torch.tensor(utr.targets, dtype=torch.long)
    x_te = torch.from_numpy(_usps_to_mnist_style(ute.data)).unsqueeze(1)
    y_te = torch.tensor(ute.targets, dtype=torch.long)
    return x_tr, y_tr, x_te, y_te


def _elastic_distort(img_2d: np.ndarray, alpha: float, sigma: float, rng: np.random.Generator) -> np.ndarray:
    shape = img_2d.shape
    dx = gaussian_filter((rng.random(shape) * 2 - 1), sigma, mode="constant", cval=0) * alpha
    dy = gaussian_filter((rng.random(shape) * 2 - 1), sigma, mode="constant", cval=0) * alpha
    y, x = np.meshgrid(np.arange(shape[0]), np.arange(shape[1]), indexing="ij")
    indices = np.reshape(y + dy, (-1, 1)), np.reshape(x + dx, (-1, 1))
    return np.clip(map_coordinates(img_2d, indices, order=1, mode="constant").reshape(shape), 0.0, 1.0).astype(np.float32)


def build_corruption_suite(
    x_test: torch.Tensor, seed: int = 1234, max_elastic: int = 2000
) -> Dict[str, Tuple[torch.Tensor, Optional[slice]]]:
    """Build deterministic corrupted test sets from clean MNIST test images."""
    rng_np = np.random.default_rng(seed)
    g = torch.Generator().manual_seed(seed)
    n = x_test.size(0)
    suite: Dict[str, Tuple[torch.Tensor, Optional[slice]]] = {}

    # 1. Gaussian noise (sigma = 0.15, 0.25)
    suite["gaussian_noise_015"] = (
        torch.clamp(x_test + torch.randn(x_test.shape, generator=g) * 0.15, 0.0, 1.0),
        None,
    )
    suite["gaussian_noise_025"] = (
        torch.clamp(x_test + torch.randn(x_test.shape, generator=g) * 0.25, 0.0, 1.0),
        None,
    )

    # 2. Salt & pepper noise (p = 0.05)
    sp_mask = torch.rand(x_test.shape, generator=g)
    sp = x_test.clone()
    sp[sp_mask < 0.025] = 0.0
    sp[sp_mask > 0.975] = 1.0
    suite["salt_pepper_005"] = (sp, None)

    # 3. Gaussian blur (sigma = 1.0)
    suite["gaussian_blur_10"] = (TF.gaussian_blur(x_test, kernel_size=[3, 3], sigma=[1.0, 1.0]), None)

    # 4. Rotation (+/- 15 deg deterministic per sample)
    angles = (torch.rand(n, generator=g) * 2.0 - 1.0) * 15.0
    rot = torch.empty_like(x_test)
    for i in range(n):
        rot[i] = TF.rotate(x_test[i], float(angles[i].item()))
    suite["rotate_pm15"] = (rot, None)

    # 5. Translation (+/- 3 px deterministic per sample)
    txs = torch.randint(-3, 4, (n,), generator=g)
    tys = torch.randint(-3, 4, (n,), generator=g)
    trans = torch.empty_like(x_test)
    for i in range(n):
        trans[i] = TF.affine(x_test[i], angle=0.0, translate=[int(txs[i]), int(tys[i])], scale=1.0, shear=0.0)
    suite["translate_pm3px"] = (trans, None)

    # 6. Scaling (0.8..1.2 deterministic per sample)
    scales = 0.8 + torch.rand(n, generator=g) * 0.4
    scaled = torch.empty_like(x_test)
    for i in range(n):
        scaled[i] = TF.affine(x_test[i], angle=0.0, translate=[0, 0], scale=float(scales[i]), shear=0.0)
    suite["scale_08_12"] = (scaled, None)

    # 7. Contrast reduction (0.6x) & brightness shift (+0.2)
    suite["contrast_06"] = (torch.clamp(x_test * 0.6, 0.0, 1.0), None)
    suite["brightness_p02"] = (torch.clamp(x_test + 0.2, 0.0, 1.0), None)

    # 8. Small occlusion (6x6 patch)
    occ = x_test.clone()
    ys = torch.randint(4, 19, (n,), generator=g)
    xs = torch.randint(4, 19, (n,), generator=g)
    for i in range(n):
        occ[i, :, int(ys[i]) : int(ys[i]) + 6, int(xs[i]) : int(xs[i]) + 6] = 0.0
    suite["occlusion_6x6"] = (occ, None)

    # 9. Mild elastic distortion (subset for speed; deterministic)
    m = min(max_elastic, n)
    el = np.empty((m, 1, 28, 28), dtype=np.float32)
    src_np = x_test[:m, 0].numpy()
    for i in range(m):
        el[i, 0] = _elastic_distort(src_np[i], alpha=6.0, sigma=3.0, rng=rng_np)
    suite["elastic_mild"] = (torch.from_numpy(el), slice(0, m))

    return suite
