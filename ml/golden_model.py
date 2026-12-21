"""Bit-accurate Python golden model matching the RTL INT8 CNN accelerator.

Matches `rtl/accelerator/pe_array.sv`, `rtl/accelerator/mem_ctrl.sv`, and
`rtl/accelerator/post_proc.sv` arithmetic bit-for-bit, parameterized by
systolic array dimension N (default 4, also supports N=8 or arbitrary N).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

OP_CONV = 0
OP_POOL = 1
OP_FC = 2
OP_HALT = 3


@dataclass
class LayerConfig:
    op: int
    in_h: int
    in_w: int
    in_c: int
    out_c: int
    kernel: int
    stride: int
    pad: int
    relu_en: int
    w_base: int
    b_base: int
    quant_mult: int
    quant_shift: int

    @classmethod
    def from_dict(cls, d: Dict) -> "LayerConfig":
        return cls(**d)

    def to_dict(self) -> Dict:
        return {
            "op": int(self.op),
            "in_h": int(self.in_h),
            "in_w": int(self.in_w),
            "in_c": int(self.in_c),
            "out_c": int(self.out_c),
            "kernel": int(self.kernel),
            "stride": int(self.stride),
            "pad": int(self.pad),
            "relu_en": int(self.relu_en),
            "w_base": int(self.w_base),
            "b_base": int(self.b_base),
            "quant_mult": int(self.quant_mult),
            "quant_shift": int(self.quant_shift),
        }

    def encode_instr(self) -> int:
        """Pack layer_cfg_t (90 bits) into a 128-bit instruction integer."""
        val = 0
        fields = [
            (self.op, 2),
            (self.in_h, 8),
            (self.in_w, 8),
            (self.in_c, 10),
            (self.out_c, 8),
            (self.kernel, 4),
            (self.stride, 4),
            (self.pad, 4),
            (self.relu_en, 1),
            (self.w_base, 12),
            (self.b_base, 8),
            (self.quant_mult, 16),
            (self.quant_shift, 5),
        ]
        for fval, bits in fields:
            mask = (1 << bits) - 1
            val = (val << bits) | (int(fval) & mask)
        return val


def pack_hw_bytes(tensor_hwc: np.ndarray) -> np.ndarray:
    """Pack int8 HxWxC tensor (C multiple of 4) into uint32 little-endian words."""
    h, w, c = tensor_hwc.shape
    assert c % 4 == 0, f"Channel count {c} must be a multiple of 4"
    u8 = tensor_hwc.astype(np.int8).view(np.uint8).reshape(h * w * (c // 4), 4)
    words = (
        u8[:, 0].astype(np.uint32)
        | (u8[:, 1].astype(np.uint32) << 8)
        | (u8[:, 2].astype(np.uint32) << 16)
        | (u8[:, 3].astype(np.uint32) << 24)
    )
    return words


def unpack_hw_words(words: np.ndarray, h: int, w: int, c: int, word_lanes: int = 4) -> np.ndarray:
    """Unpack integer words (each holding `word_lanes` INT8 lanes) into int8 [H, W, C]."""
    assert c % word_lanes == 0
    total_groups = h * w * (c // word_lanes)
    assert len(words) >= total_groups, f"Need {total_groups} words, got {len(words)}"
    out = np.zeros((total_groups, word_lanes), dtype=np.int8)
    w_slice = words[:total_groups]
    for b in range(word_lanes):
        out[:, b] = ((w_slice >> (8 * b)) & 0xFF).astype(np.uint8).view(np.int8)
    return out.reshape(h, w, c)


def read_hex_words(path: Path, width_bits: int = 32) -> List[int]:
    words: List[int] = []
    with open(path, "r", encoding="ascii") as f:
        for line in f:
            s = line.strip()
            if s:
                words.append(int(s, 16))
    return words


def write_hex_words(path: Path, words: List[int], width_bits: int = 32) -> None:
    hex_chars = width_bits // 4
    mask = (1 << width_bits) - 1
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="ascii") as f:
        for w in words:
            f.write(f"{int(w) & mask:0{hex_chars}x}\n")


def unpack_weights_hw(
    weight_words: List[int], cfg: LayerConfig, array_n: int = 4
) -> np.ndarray:
    """Unpack RTL weight memory into shape [out_c, kernel, kernel, in_c] int8.

    In RTL `mem_ctrl.sv`:
      weight_read_addr = w_base + ((group * chunks + chunk) * N + row)
      where chunk iterates (ky, kx, icg) fastest-to-slowest = icg, kx, ky
      and row is input channel lane [0..N-1], byte lane c is output channel lane [0..N-1].
    """
    in_c_groups = cfg.in_c // array_n
    out_groups = cfg.out_c // array_n
    k = cfg.kernel
    chunks = k * k * in_c_groups
    w = np.zeros((cfg.out_c, k, k, cfg.in_c), dtype=np.int8)
    addr = cfg.w_base
    for og in range(out_groups):
        for ky in range(k):
            for kx in range(k):
                for icg in range(in_c_groups):
                    for r in range(array_n):
                        word = weight_words[addr]
                        addr += 1
                        for c in range(array_n):
                            b = (word >> (8 * c)) & 0xFF
                            if b >= 128:
                                b -= 256
                            w[og * array_n + c, ky, kx, icg * array_n + r] = b
    return w


def pack_weights_hw(
    weights_okki: np.ndarray, array_n: int = 4
) -> List[int]:
    """Pack int8 weights [out_c, k, k, in_c] into RTL weight words (each N bytes)."""
    out_c, ky_len, kx_len, in_c = weights_okki.shape
    assert ky_len == kx_len
    assert out_c % array_n == 0 and in_c % array_n == 0
    in_c_groups = in_c // array_n
    out_groups = out_c // array_n
    words: List[int] = []
    for og in range(out_groups):
        for ky in range(ky_len):
            for kx in range(kx_len):
                for icg in range(in_c_groups):
                    for r in range(array_n):
                        word = 0
                        for c in range(array_n):
                            bv = int(weights_okki[og * array_n + c, ky, kx, icg * array_n + r]) & 0xFF
                            word |= bv << (8 * c)
                        words.append(word)
    return words


def unpack_biases_hw(
    bias_words: List[int], cfg: LayerConfig, array_n: int = 4
) -> np.ndarray:
    """Unpack RTL 32*N-bit bias words into int32 [out_c]."""
    out_groups = cfg.out_c // array_n
    b = np.zeros((cfg.out_c,), dtype=np.int32)
    for og in range(out_groups):
        word = bias_words[cfg.b_base + og]
        for c in range(array_n):
            v = (word >> (32 * c)) & 0xFFFFFFFF
            if v >= (1 << 31):
                v -= (1 << 32)
            b[og * array_n + c] = v
    return b


def pack_biases_hw(biases: np.ndarray, array_n: int = 4) -> List[int]:
    """Pack int32 biases [out_c] into RTL 32*N-bit vector words."""
    out_c = len(biases)
    assert out_c % array_n == 0
    out_groups = out_c // array_n
    words: List[int] = []
    for og in range(out_groups):
        word = 0
        for c in range(array_n):
            v = int(biases[og * array_n + c]) & 0xFFFFFFFF
            word |= v << (32 * c)
        words.append(word)
    return words


def requantize_rtl(
    acc: np.ndarray, bias: np.ndarray, quant_mult: int, quant_shift: int, relu_en: int
) -> np.ndarray:
    """Exact bit-accurate replica of `post_proc.sv` fixed-point requantization.

    Uses Python-exact / int64 signed math matching:
      biased  = int33(acc) + int32(bias)
      product = biased * uint16(quant_mult)
      shifted = (product + (1 << (quant_shift - 1))) >> quant_shift  (if shift > 0)
      if relu_en and shifted < 0 -> 0
      clip to [-128, 127]
    """
    biased = acc.astype(np.int64) + bias.astype(np.int64)
    # Match 33-bit signed wrap behavior only if overflowing 32-bit sum (int64 covers full 33-bit exactness)
    product = biased * np.int64(int(quant_mult) & 0xFFFF)
    if quant_shift > 0:
        rounding = np.int64(1 << (quant_shift - 1))
        shifted = (product + rounding) >> quant_shift
    else:
        shifted = product
    if relu_en:
        shifted = np.where(shifted < 0, 0, shifted)
    clipped = np.clip(shifted, -128, 127)
    return clipped.astype(np.int8)


def run_conv_int8(
    inp: np.ndarray, weights_okki: np.ndarray, biases: np.ndarray, cfg: LayerConfig
) -> np.ndarray:
    """Exact INT8 conv matching RTL accumulation & post_proc (inp: [H, W, C_in])."""
    h, w, c_in = inp.shape
    out_c, k, _, wc_in = weights_okki.shape
    assert c_in == wc_in == cfg.in_c
    assert out_c == cfg.out_c
    pad = cfg.pad
    stride = cfg.stride
    out_h = (h + 2 * pad - k) // stride + 1
    out_w = (w + 2 * pad - k) // stride + 1
    if pad > 0:
        padded = np.pad(inp, ((pad, pad), (pad, pad), (0, 0)), mode="constant", constant_values=0)
    else:
        padded = inp

    # Build im2col matrix [out_h * out_w, k * k * c_in]
    patches = np.empty((out_h, out_w, k * k * c_in), dtype=np.int32)
    idx = 0
    for ky in range(k):
        for kx in range(k):
            patches[:, :, idx : idx + c_in] = padded[
                ky : ky + out_h * stride : stride,
                kx : kx + out_w * stride : stride,
                :,
            ]
            idx += c_in
    col = patches.reshape(out_h * out_w, k * k * c_in)
    w_mat = weights_okki.reshape(out_c, k * k * c_in).astype(np.int32)
    # Use int64 to match exact mathematical sum (wait: RTL accumulates in signed 32-bit; check overflow)
    acc = (col.astype(np.int64) @ w_mat.T.astype(np.int64))
    # Wrap to signed 32-bit to mirror hardware accumulator semantics
    acc32 = ((acc + (1 << 31)) & ((1 << 32) - 1)) - (1 << 31)
    out = requantize_rtl(acc32, biases.reshape(1, out_c), cfg.quant_mult, cfg.quant_shift, cfg.relu_en)
    return out.reshape(out_h, out_w, out_c)


def run_pool_int8(inp: np.ndarray, cfg: LayerConfig) -> np.ndarray:
    """2x2 stride-2 signed max pooling matching `post_proc.sv`."""
    h, w, c = inp.shape
    assert cfg.kernel == 2 and cfg.stride == 2 and cfg.pad == 0
    assert h % 2 == 0 and w % 2 == 0
    reshaped = inp.reshape(h // 2, 2, w // 2, 2, c)
    return reshaped.max(axis=(1, 3)).astype(np.int8)


def run_network_int8(
    inp_hwc: np.ndarray,
    configs: List[LayerConfig],
    weights_list: List[np.ndarray],
    biases_list: List[np.ndarray],
) -> List[np.ndarray]:
    """Execute full layer sequence, returning list of output tensors per layer."""
    outputs: List[np.ndarray] = []
    x = inp_hwc.astype(np.int8)
    for cfg, w, b in zip(configs, weights_list, biases_list):
        if cfg.op == OP_CONV:
            x = run_conv_int8(x, w, b, cfg)
        elif cfg.op == OP_POOL:
            x = run_pool_int8(x, cfg)
        elif cfg.op == OP_FC:
            flat = x.reshape(1, 1, -1)
            if flat.shape[2] < cfg.in_c:
                flat = np.pad(flat, ((0, 0), (0, 0), (0, cfg.in_c - flat.shape[2])))
            x = run_conv_int8(flat, w, b, cfg)
        elif cfg.op == OP_HALT:
            break
        outputs.append(x)
    return outputs


def load_exported_vector_dir(vec_dir: Path, array_n: int = 4):
    """Load an exported vector directory into (input_hwc, configs, weights, biases, goldens).

    Shared model files (layer_configs.json, weights.hex, biases.hex) are looked up
    in `vec_dir` first, falling back to `vec_dir.parent.parent` (for deduplicated
    `vectors/upgraded/n{4,8}/samples/<id>/` layouts).
    """
    shared_dir = vec_dir if (vec_dir / "layer_configs.json").exists() else vec_dir.parent.parent
    with open(shared_dir / "layer_configs.json", "r", encoding="utf-8") as f:
        cfgs = [LayerConfig.from_dict(d) for d in json.load(f)]
    weight_words = read_hex_words(shared_dir / "weights.hex", array_n * 8)
    bias_words = read_hex_words(shared_dir / "biases.hex", array_n * 32)
    inp_words = np.array(read_hex_words(vec_dir / "input.hex", array_n * 8), dtype=object if array_n > 4 else np.uint32)
    if array_n <= 4:
        inp = unpack_hw_words(inp_words, cfgs[0].in_h, cfgs[0].in_w, cfgs[0].in_c, array_n)
    else:
        inp = unpack_hw_words_py(read_hex_words(vec_dir / "input.hex", array_n * 8), cfgs[0].in_h, cfgs[0].in_w, cfgs[0].in_c, array_n)

    weights_list = []
    biases_list = []
    for cfg in cfgs:
        if cfg.op in (OP_CONV, OP_FC):
            weights_list.append(unpack_weights_hw(weight_words, cfg, array_n))
            biases_list.append(unpack_biases_hw(bias_words, cfg, array_n))
        else:
            weights_list.append(None)
            biases_list.append(None)

    goldens = []
    for idx in range(len(cfgs)):
        gp = vec_dir / f"golden_layer{idx}.hex"
        if gp.exists():
            cfg = cfgs[idx]
            if cfg.op == OP_CONV:
                oh = (cfg.in_h + 2 * cfg.pad - cfg.kernel) // cfg.stride + 1
                ow = (cfg.in_w + 2 * cfg.pad - cfg.kernel) // cfg.stride + 1
            elif cfg.op == OP_POOL:
                oh, ow = cfg.in_h // 2, cfg.in_w // 2
            else:
                oh, ow = 1, 1
            if array_n <= 4:
                gw = np.array(read_hex_words(gp, array_n * 8), dtype=np.uint32)
                goldens.append(unpack_hw_words(gw, oh, ow, cfg.out_c, array_n))
            else:
                goldens.append(unpack_hw_words_py(read_hex_words(gp, array_n * 8), oh, ow, cfg.out_c, array_n))
        else:
            goldens.append(None)
    return inp, cfgs, weights_list, biases_list, goldens


def unpack_hw_words_py(words: List[int], h: int, w: int, c: int, word_lanes: int) -> np.ndarray:
    """Arbitrary-width word unpacker supporting >64-bit / 64-bit words safely."""
    assert c % word_lanes == 0
    total_groups = h * w * (c // word_lanes)
    assert len(words) >= total_groups
    out = np.zeros((total_groups, word_lanes), dtype=np.int8)
    for idx in range(total_groups):
        wv = words[idx]
        for b in range(word_lanes):
            bv = (wv >> (8 * b)) & 0xFF
            out[idx, b] = bv - 256 if bv >= 128 else bv
    return out.reshape(h, w, c)


def verify_vector_dir(vec_dir: Path, array_n: int = 4) -> Tuple[bool, str]:
    inp, cfgs, wlist, blist, goldens = load_exported_vector_dir(vec_dir, array_n)
    outs = run_network_int8(inp, cfgs, wlist, blist)
    for idx, (out, g) in enumerate(zip(outs, goldens)):
        if g is None:
            continue
        if out.shape != g.shape or not np.array_equal(out, g):
            diff = np.abs(out.astype(np.int32) - g.astype(np.int32))
            max_d = int(diff.max())
            mism = int((out != g).sum())
            return False, f"Layer {idx} mismatch: {mism}/{out.size} elements differ (max diff={max_d})"
    return True, f"All {len(outs)} layers bit-exact"


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    subset = root / "vectors" / "mnist_rtl_subset"
    ok_all = True
    for d in sorted(subset.iterdir()):
        if not d.is_dir():
            continue
        ok, msg = verify_vector_dir(d)
        print(f"Sample {d.name:>2}: {'PASS' if ok else 'FAIL'} - {msg}")
        ok_all = ok_all and ok
    ok_s, msg_s = verify_vector_dir(root / "vectors" / "smoke")
    print(f"Smoke    : {'PASS' if ok_s else 'FAIL'} - {msg_s}")
    raise SystemExit(0 if (ok_all and ok_s) else 1)
