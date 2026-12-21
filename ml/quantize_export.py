"""Symmetric INT8 quantization, RTL export (N=4 and N=8), and evaluation metrics."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import torch
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support

from golden_model import (
    OP_CONV,
    OP_FC,
    OP_HALT,
    OP_POOL,
    LayerConfig,
    load_exported_vector_dir,
    pack_biases_hw,
    pack_weights_hw,
    requantize_rtl,
    run_network_int8,
    write_hex_words,
)
from model import CompactCNN


def compute_multiplier_shift(real_scale: float, max_shift: int = 30) -> Tuple[int, int]:
    """Choose (quant_mult: uint16, quant_shift: uint5 in 0..30) minimizing relative error."""
    assert real_scale > 0.0, f"real_scale must be positive, got {real_scale}"
    # Prefer the largest shift whose rounded multiplier fits in uint16 [1, 65535]
    best_m, best_s = 1, 0
    best_err = float("inf")
    for s in range(0, max_shift + 1):
        m = int(round(real_scale * (1 << s)))
        if 1 <= m <= 65535:
            approx = m / float(1 << s)
            err = abs(approx - real_scale) / real_scale
            # Tie-break toward higher shift (more precision) when matching
            if err <= best_err + 1e-12:
                best_err = err
                best_m = m
                best_s = s
    return best_m, best_s


def _round_half_away_or_nearest(x: np.ndarray) -> np.ndarray:
    return np.rint(x)


def calibrate_activation_scales(
    folded: CompactCNN,
    x_calib: torch.Tensor,
    percentile: float = 100.0,
) -> Tuple[float, float, float]:
    """Calibrate symmetric INT8 activation scales from training calibration set."""
    folded.eval()
    with torch.no_grad():
        a1, a2, logits = folded.forward_with_acts(x_calib)
    scales: List[float] = []
    for tensor in (a1, a2, logits):
        abs_vals = tensor.abs().numpy().ravel()
        if percentile >= 100.0:
            peak = float(abs_vals.max())
        else:
            peak = float(np.percentile(abs_vals, percentile))
        scales.append(max(peak / 127.0, 1e-8))
    return (scales[0], scales[1], scales[2])


def quantize_folded_model(
    folded: CompactCNN,
    act_scales: Tuple[float, float, float],
    input_scale: float = 1.0 / 127.0,
) -> Dict:
    """Quantize folded CompactCNN into exact RTL-ready unpadded INT8 tensors + scales."""
    folded.eval()
    s0, s1, s2 = act_scales
    in_scales = [input_scale, s0, s1]
    out_scales = [s0, s1, s2]

    layers = [folded.conv1, folded.conv2, folded.fc]
    q_weights: List[np.ndarray] = []
    q_biases: List[np.ndarray] = []
    w_scales: List[float] = []
    q_mults: List[int] = []
    q_shifts: List[int] = []

    for lyr, s_in, s_out in zip(layers, in_scales, out_scales):
        w_f = lyr.weight.detach().numpy().astype(np.float64)
        b_f = lyr.bias.detach().numpy().astype(np.float64)
        w_max = float(np.abs(w_f).max())
        s_w = max(w_max / 127.0, 1e-12)
        wq = np.clip(_round_half_away_or_nearest(w_f / s_w), -128, 127).astype(np.int8)
        bq = np.clip(
            _round_half_away_or_nearest(b_f / (s_in * s_w)), -(1 << 30), (1 << 30) - 1
        ).astype(np.int32)
        real_m = (s_in * s_w) / s_out
        qm, qs = compute_multiplier_shift(real_m, max_shift=25)
        # Convert conv weight [out_c, in_c, kh, kw] -> RTL [out_c, kh, kw, in_c]
        if wq.ndim == 4:
            wq_okki = np.transpose(wq, (0, 2, 3, 1)).copy()
        else:
            # FC [out_c, 392] -> [out_c, 1, 1, 392] (already HWC-flattened)
            wq_okki = wq.reshape(wq.shape[0], 1, 1, wq.shape[1]).copy()
        q_weights.append(wq_okki)
        q_biases.append(bq)
        w_scales.append(s_w)
        q_mults.append(qm)
        q_shifts.append(qs)

    return {
        "input_scale": input_scale,
        "activation_scales": list(act_scales),
        "weight_scales": w_scales,
        "weights_okki": q_weights,
        "biases_i32": q_biases,
        "quant_mults": q_mults,
        "quant_shifts": q_shifts,
    }


def build_padded_network(
    qmodel: Dict, array_n: int = 4
) -> Tuple[List[LayerConfig], List[Optional[np.ndarray]], List[Optional[np.ndarray]], List[int], List[int]]:
    """Pad unpadded quantized model channels to multiples of array_n and pack RTL memory."""

    def pad_to(v: int, m: int) -> int:
        return ((v + m - 1) // m) * m

    w0_raw, w1_raw, w2_raw = qmodel["weights_okki"]
    b0_raw, b1_raw, b2_raw = qmodel["biases_i32"]
    qm0, qm1, qm2 = qmodel["quant_mults"]
    qs0, qs1, qs2 = qmodel["quant_shifts"]

    c1_in = pad_to(1, array_n)
    c1_out = pad_to(8, array_n)
    c2_in = c1_out
    c2_out = pad_to(8, array_n)
    fc_in = pad_to(7 * 7 * c2_out, array_n)
    fc_out = pad_to(10, array_n)

    def pad_w(w: np.ndarray, oc: int, ic: int) -> np.ndarray:
        out = np.zeros((oc, w.shape[1], w.shape[2], ic), dtype=np.int8)
        out[: w.shape[0], :, :, : w.shape[3]] = w
        return out

    def pad_b(b: np.ndarray, oc: int) -> np.ndarray:
        out = np.zeros((oc,), dtype=np.int32)
        out[: b.shape[0]] = b
        return out

    w0 = pad_w(w0_raw, c1_out, c1_in)
    b0 = pad_b(b0_raw, c1_out)
    w1 = pad_w(w1_raw, c2_out, c2_in)
    b1 = pad_b(b1_raw, c2_out)
    w2 = pad_w(w2_raw, fc_out, fc_in)
    b2 = pad_b(b2_raw, fc_out)

    w_words: List[int] = []
    b_words: List[int] = []

    w0_base = len(w_words)
    b0_base = len(b_words)
    w_words.extend(pack_weights_hw(w0, array_n))
    b_words.extend(pack_biases_hw(b0, array_n))

    w1_base = len(w_words)
    b1_base = len(b_words)
    w_words.extend(pack_weights_hw(w1, array_n))
    b_words.extend(pack_biases_hw(b1, array_n))

    w2_base = len(w_words)
    b2_base = len(b_words)
    w_words.extend(pack_weights_hw(w2, array_n))
    b_words.extend(pack_biases_hw(b2, array_n))

    configs = [
        LayerConfig(OP_CONV, 28, 28, c1_in, c1_out, 3, 1, 1, 1, w0_base, b0_base, qm0, qs0),
        LayerConfig(OP_POOL, 28, 28, c1_out, c1_out, 2, 2, 0, 0, 0, 0, 1, 0),
        LayerConfig(OP_CONV, 14, 14, c2_in, c2_out, 3, 1, 1, 1, w1_base, b1_base, qm1, qs1),
        LayerConfig(OP_POOL, 14, 14, c2_out, c2_out, 2, 2, 0, 0, 0, 0, 1, 0),
        LayerConfig(OP_FC, 1, 1, fc_in, fc_out, 1, 1, 0, 0, w2_base, b2_base, qm2, qs2),
    ]
    w_list: List[Optional[np.ndarray]] = [w0, None, w1, None, w2]
    b_list: List[Optional[np.ndarray]] = [b0, None, b1, None, b2]
    return configs, w_list, b_list, w_words, b_words


def quantize_input_images(x_tensor: torch.Tensor, input_scale: float = 1.0 / 127.0) -> np.ndarray:
    """Convert float32 [N, 1, 28, 28] in [0, 1] -> int8 [N, 28, 28, 1]."""
    arr = x_tensor.numpy().transpose(0, 2, 3, 1)
    q = np.clip(np.rint(arr / input_scale), -128, 127).astype(np.int8)
    return q


def eval_int8_batched(
    x_tensor: torch.Tensor,
    y_true: np.ndarray,
    configs: List[LayerConfig],
    w_list: List[Optional[np.ndarray]],
    b_list: List[Optional[np.ndarray]],
    input_scale: float = 1.0 / 127.0,
    batch_size: int = 500,
) -> np.ndarray:
    """Fast vectorized bit-exact RTL arithmetic evaluation returning int8 logits [N, 10]."""
    x_q_all = quantize_input_images(x_tensor, input_scale)
    c1_in = configs[0].in_c
    n_samples = len(y_true)
    logits_out = np.zeros((n_samples, 10), dtype=np.int8)

    # Precompute FC and conv weight matrices
    w0 = w_list[0].reshape(configs[0].out_c, -1).astype(np.int64)  # [oc, 9*ic]
    b0 = b_list[0].astype(np.int64)
    w1 = w_list[2].reshape(configs[2].out_c, -1).astype(np.int64)
    b1 = b_list[2].astype(np.int64)
    w2 = w_list[4].reshape(configs[4].out_c, -1).astype(np.int64)
    b2 = b_list[4].astype(np.int64)

    def conv3x3_batch(x_b: np.ndarray, w_mat: np.ndarray, b_vec: np.ndarray, cfg: LayerConfig) -> np.ndarray:
        bsz, h, w, cin = x_b.shape
        padded = np.pad(x_b, ((0, 0), (1, 1), (1, 1), (0, 0)), mode="constant", constant_values=0)
        patches = np.empty((bsz, h, w, 9 * cin), dtype=np.int32)
        idx = 0
        for ky in range(3):
            for kx in range(3):
                patches[:, :, :, idx : idx + cin] = padded[:, ky : ky + h, kx : kx + w, :]
                idx += cin
        acc = patches.reshape(-1, 9 * cin).astype(np.int64) @ w_mat.T
        acc32 = ((acc + (1 << 31)) & ((1 << 32) - 1)) - (1 << 31)
        out = requantize_rtl(acc32, b_vec.reshape(1, -1), cfg.quant_mult, cfg.quant_shift, cfg.relu_en)
        return out.reshape(bsz, h, w, cfg.out_c)

    for start in range(0, n_samples, batch_size):
        end = min(start + batch_size, n_samples)
        xb = x_q_all[start:end]
        if c1_in > 1:
            pad_c = np.zeros((end - start, 28, 28, c1_in), dtype=np.int8)
            pad_c[:, :, :, :1] = xb
            xb = pad_c
        h0 = conv3x3_batch(xb, w0, b0, configs[0])
        h1 = h0.reshape(-1, 14, 2, 14, 2, configs[0].out_c).max(axis=(2, 4))
        h2 = conv3x3_batch(h1, w1, b1, configs[2])
        h3 = h2.reshape(-1, 7, 2, 7, 2, configs[2].out_c).max(axis=(2, 4))
        flat = h3.reshape(end - start, -1)
        if flat.shape[1] < configs[4].in_c:
            flat_pad = np.zeros((end - start, configs[4].in_c), dtype=np.int8)
            flat_pad[:, : flat.shape[1]] = flat
            flat = flat_pad
        acc_fc = flat.astype(np.int64) @ w2.T
        acc_fc32 = ((acc_fc + (1 << 31)) & ((1 << 32) - 1)) - (1 << 31)
        out_fc = requantize_rtl(
            acc_fc32, b2.reshape(1, -1), configs[4].quant_mult, configs[4].quant_shift, configs[4].relu_en
        )
        logits_out[start:end] = out_fc[:, :10]
    return logits_out


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Dict:
    acc = float((y_true == y_pred).mean())
    prec, rec, f1, _ = precision_recall_fscore_support(
        y_true, y_pred, average="macro", zero_division=0
    )
    cm = confusion_matrix(y_true, y_pred, labels=list(range(10)))
    per_class = {
        str(c): round(float(cm[c, c] / cm[c].sum()), 6) if cm[c].sum() > 0 else 0.0
        for c in range(10)
    }
    return {
        "accuracy": round(acc, 6),
        "accuracy_pct": round(acc * 100.0, 3),
        "macro_precision": round(float(prec), 6),
        "macro_recall": round(float(rec), 6),
        "macro_f1": round(float(f1), 6),
        "per_class_accuracy": per_class,
        "confusion_matrix": cm.tolist(),
    }


def eval_fp32(model: CompactCNN, x: torch.Tensor, y_true: np.ndarray, batch_size: int = 512) -> Dict:
    model.eval()
    preds: List[np.ndarray] = []
    with torch.no_grad():
        for start in range(0, len(y_true), batch_size):
            end = min(start + batch_size, len(y_true))
            logits = model(x[start:end])
            preds.append(logits.argmax(dim=1).numpy())
    y_pred = np.concatenate(preds)
    return compute_metrics(y_true, y_pred)


def pack_words_generic(tensor_hwc: np.ndarray, word_lanes: int) -> List[int]:
    h, w, c = tensor_hwc.shape
    assert c % word_lanes == 0
    flat = tensor_hwc.astype(np.int8).reshape(h * w * (c // word_lanes), word_lanes)
    words: List[int] = []
    for row in flat:
        val = 0
        for b in range(word_lanes):
            val |= (int(row[b]) & 0xFF) << (8 * b)
        words.append(val)
    return words


def export_vector_set(
    out_dir: Path,
    qmodel: Dict,
    array_n: int,
    sample_images: Dict[str, Tuple[torch.Tensor, int]],
    checkpoint_sha256: str,
    calib_count: int,
    seed: int,
) -> None:
    """Export RTL-ready hex vectors for both array_n=4 (32b words) and array_n=8 (64b words)."""
    configs, w_list, b_list, w_words, b_words = build_padded_network(qmodel, array_n=array_n)
    instr_words = [cfg.encode_instr() for cfg in configs] + [LayerConfig(OP_HALT, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0).encode_instr()]
    w_bits = array_n * 8
    b_bits = array_n * 32
    f_bits = array_n * 8

    quant_meta = {
        "array_n": array_n,
        "input_scale": qmodel["input_scale"],
        "activation_scales": qmodel["activation_scales"],
        "weight_scales": qmodel["weight_scales"],
        "sample_count": calib_count,
        "seed": seed,
        "checkpoint_sha256": checkpoint_sha256,
    }
    cfg_json = [c.to_dict() for c in configs]

    # Save shared model weights/biases/instructions once at out_dir root
    write_hex_words(out_dir / "weights.hex", w_words, w_bits)
    write_hex_words(out_dir / "biases.hex", b_words, b_bits)
    write_hex_words(out_dir / "instructions.hex", instr_words, 128)
    with open(out_dir / "layer_configs.json", "w", encoding="utf-8") as f:
        json.dump(cfg_json, f, indent=2)
    with open(out_dir / "quantization.json", "w", encoding="utf-8") as f:
        json.dump(quant_meta, f, indent=2)

    labels_meta = {}
    for sid, (img_t, lbl) in sample_images.items():
        sdir = out_dir / "samples" / sid
        sdir.mkdir(parents=True, exist_ok=True)
        q_img = quantize_input_images(img_t.unsqueeze(0), qmodel["input_scale"])[0]  # [28,28,1]
        c1_in = configs[0].in_c
        inp_pad = np.zeros((28, 28, c1_in), dtype=np.int8)
        inp_pad[:, :, :1] = q_img
        outs = run_network_int8(inp_pad, configs, w_list, b_list)

        write_hex_words(sdir / "input.hex", pack_words_generic(inp_pad, array_n), f_bits)
        write_hex_words(sdir / "weights.hex", w_words, w_bits)
        write_hex_words(sdir / "biases.hex", b_words, b_bits)
        write_hex_words(sdir / "instructions.hex", instr_words, 128)
        with open(sdir / "layer_configs.json", "w", encoding="utf-8") as f:
            json.dump(cfg_json, f, indent=2)
        with open(sdir / "quantization.json", "w", encoding="utf-8") as f:
            json.dump(quant_meta, f, indent=2)
        for li, ot in enumerate(outs):
            write_hex_words(sdir / f"golden_layer{li}.hex", pack_words_generic(ot, array_n), f_bits)
        logits = [int(v) for v in outs[-1].reshape(-1)[:10]]
        pred = int(np.argmax(logits))
        labels_meta[sid] = {"label": int(lbl), "predicted": pred, "logits": logits}

    with open(out_dir / "samples_manifest.json", "w", encoding="utf-8") as f:
        json.dump(labels_meta, f, indent=2)


def eval_baseline_exported_vectors(vec_dir: Path, x_dict: Dict[str, Tuple[torch.Tensor, np.ndarray]]) -> Dict:
    """Evaluate the original baseline model stored in `vectors/smoke/`."""
    _, cfgs, wlist, blist, _ = load_exported_vector_dir(vec_dir, array_n=4)
    with open(vec_dir / "quantization.json", "r", encoding="utf-8") as f:
        qmeta = json.load(f)
    in_scale = float(qmeta["input_scale"])
    results = {}
    for name, (xt, yt) in x_dict.items():
        logits = eval_int8_batched(xt, yt, cfgs, wlist, blist, input_scale=in_scale)
        preds = logits.argmax(axis=1)
        results[name] = compute_metrics(yt, preds)
    return results


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
