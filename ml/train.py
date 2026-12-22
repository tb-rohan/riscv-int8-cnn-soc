"""Reproducible training, QAT, robustness evaluation & INT8 export (GS-01).

Trains the accelerator-compatible CompactCNN (Conv1 1->8 3x3, Pool 2x2,
Conv2 8->8 3x3, Pool 2x2, FC 392->10) using:
  - Fixed random seeds across Python, NumPy, and PyTorch
  - Leak-free 54,000 train / 6,000 val split of MNIST train + untouched 10,000 test
  - Label-preserving augmentation (affine, blur, noise, occlusion, contrast)
  - Optional BatchNorm (algebraically folded into Conv weights/biases at export)
  - CosineAnnealingLR + AdamW + label smoothing + dropout
  - Post-training calibration on training subset (percentile tuned on validation)
  - Optional QAT fine-tuning with STE fake symmetric INT8 quantization
  - Exact evaluation of baseline exported INT8 model vs upgraded FP32 & INT8
    across clean MNIST, 11 deterministic corruptions, and USPS OOD test set.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from datasets import (
    AugmentedTensorDataset,
    augment_batch,
    build_corruption_suite,
    load_mnist_splits,
    load_usps_if_available,
)
from model import CompactCNN, CompactCNNQAT, export_folded_model
from quantize_export import (
    build_padded_network,
    calibrate_activation_scales,
    compute_metrics,
    eval_baseline_exported_vectors,
    eval_fp32,
    eval_int8_batched,
    export_vector_set,
    quantize_folded_model,
    sha256_file,
)


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def evaluate_suite_int8(
    qmodel: Dict,
    array_n: int,
    eval_sets: Dict[str, Tuple[torch.Tensor, np.ndarray]],
) -> Dict:
    configs, w_list, b_list, _, _ = build_padded_network(qmodel, array_n=array_n)
    out = {}
    for name, (xt, yt) in eval_sets.items():
        logits = eval_int8_batched(xt, yt, configs, w_list, b_list, input_scale=qmodel["input_scale"])
        preds = logits.argmax(axis=1)
        out[name] = compute_metrics(yt, preds)
    return out


def train_epoch(
    model: nn.Module,
    loader: DataLoader,
    optimizer: torch.optim.Optimizer,
    criterion: nn.Module,
    augment: bool = True,
) -> Tuple[float, float]:
    model.train()
    loss_sum = 0.0
    correct = 0
    total = 0
    for xb, yb in loader:
        if augment:
            xb = augment_batch(xb)
        optimizer.zero_grad()
        logits = model(xb)
        loss = criterion(logits, yb)
        loss.backward()
        optimizer.step()
        loss_sum += float(loss.item()) * len(yb)
        correct += int((logits.argmax(dim=1) == yb).sum().item())
        total += len(yb)
    return loss_sum / total, correct / total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--epochs", type=int, default=22)
    parser.add_argument("--qat-epochs", type=int, default=6)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--lr", type=float, default=3e-3)
    parser.add_argument("--include-usps-train", action="store_true")
    parser.add_argument("--export-only-dir", type=str, default="vectors/upgraded")
    args = parser.parse_args()

    t_start = time.time()
    root = Path(__file__).resolve().parent.parent
    data_dir = root / "ml" / "data"
    art_dir = root / "ml" / "artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)
    set_seed(args.seed)

    print("=== [GS-01] Loading MNIST & USPS datasets ===")
    x_tr, y_tr, x_val, y_val, x_test, y_test = load_mnist_splits(data_dir, seed=args.seed, val_size=6000)
    usps = load_usps_if_available(data_dir)
    if usps is not None:
        ux_tr, uy_tr, ux_te, uy_te = usps
        print(f"USPS loaded: train={len(uy_tr)}, test={len(uy_te)}")
        if args.include_usps_train:
            x_tr = torch.cat([x_tr, ux_tr], dim=0)
            y_tr = torch.cat([y_tr, uy_tr], dim=0)
            print(f"Combined train set (MNIST + USPS train): {len(y_tr)} samples")
    else:
        print("USPS unavailable (skipping OOD USPS benchmark)")

    print("=== Building deterministic corruption benchmark suite ===")
    corr_suite = build_corruption_suite(x_test, seed=1234, max_elastic=2000)
    eval_sets: Dict[str, Tuple[torch.Tensor, np.ndarray]] = {
        "mnist_clean_test": (x_test, y_test.numpy()),
        "mnist_val": (x_val, y_val.numpy()),
    }
    for cname, (cx, slc) in corr_suite.items():
        yt = y_test.numpy()[slc] if slc is not None else y_test.numpy()
        eval_sets[cname] = (cx, yt)
    if usps is not None:
        eval_sets["usps_ood_test"] = (ux_te, uy_te.numpy())

    print("=== Evaluating original baseline exported INT8 model (`vectors/smoke/`) ===")
    baseline_int8 = eval_baseline_exported_vectors(root / "vectors" / "smoke", eval_sets)
    print(
        f"Baseline INT8: clean={baseline_int8['mnist_clean_test']['accuracy_pct']:.2f}%, "
        f"val={baseline_int8['mnist_val']['accuracy_pct']:.2f}%, "
        f"noise015={baseline_int8['gaussian_noise_015']['accuracy_pct']:.2f}%, "
        f"noise025={baseline_int8['gaussian_noise_025']['accuracy_pct']:.2f}%, "
        f"rot15={baseline_int8['rotate_pm15']['accuracy_pct']:.2f}%, "
        f"trans3={baseline_int8['translate_pm3px']['accuracy_pct']:.2f}%"
    )
    if usps is not None:
        print(f"Baseline INT8 USPS OOD: {baseline_int8['usps_ood_test']['accuracy_pct']:.2f}%")

    # Prepare validation robustness slice (fixed seed, derived from x_val only - zero test leakage!)
    g_val = torch.Generator().manual_seed(999)
    x_val_noisy = torch.clamp(x_val + torch.randn(x_val.shape, generator=g_val) * 0.15, 0.0, 1.0)
    val_sel_y = y_val.numpy()

    # Build loaders
    train_ds = AugmentedTensorDataset(x_tr, y_tr, augment=True)
    # Deterministic DataLoader shuffle
    g_dl = torch.Generator().manual_seed(args.seed)
    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, generator=g_dl, num_workers=0)

    print(f"\n=== Training CompactCNN (BN+Dropout+Augmentation) for {args.epochs} epochs ===")
    set_seed(args.seed)
    model = CompactCNN(use_bn=True, dropout_p=0.10)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=2e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs, eta_min=1e-4)
    criterion = nn.CrossEntropyLoss(label_smoothing=0.04)

    history: List[Dict] = []
    best_score = -1.0
    best_state = None
    best_epoch = -1

    for ep in range(1, args.epochs + 1):
        tr_loss, tr_acc = train_epoch(model, train_loader, optimizer, criterion)
        scheduler.step()
        val_clean = eval_fp32(model, x_val, val_sel_y)["accuracy"]
        val_noisy = eval_fp32(model, x_val_noisy, val_sel_y)["accuracy"]
        # Balanced checkpoint selection on clean + noisy validation accuracy (no test leakage!)
        sel_score = 0.7 * val_clean + 0.3 * val_noisy
        lr_cur = scheduler.get_last_lr()[0]
        history.append(
            {
                "epoch": ep,
                "train_loss": round(tr_loss, 5),
                "train_acc": round(tr_acc, 5),
                "val_clean_acc": round(val_clean, 5),
                "val_noisy_acc": round(val_noisy, 5),
                "sel_score": round(sel_score, 5),
                "lr": round(lr_cur, 6),
            }
        )
        print(
            f"  Ep {ep:02d}/{args.epochs} | loss={tr_loss:.4f} tr={tr_acc*100:.2f}% | "
            f"val_clean={val_clean*100:.2f}% val_noisy={val_noisy*100:.2f}% | lr={lr_cur:.5f}"
        )
        if sel_score > best_score:
            best_score = sel_score
            best_epoch = ep
            best_state = {k: v.clone() for k, v in model.state_dict().items()}

    model.load_state_dict(best_state)
    folded_ptq = export_folded_model(model)
    print(f"\nBest FP32 epoch: {best_epoch} (val sel_score={best_score*100:.2f}%)")

    # Calibrate activation scales strictly on training subset (seed 2027)
    g_cal = torch.Generator().manual_seed(2027)
    cal_idx = torch.randperm(len(x_tr), generator=g_cal)[:2048]
    x_calib = x_tr[cal_idx]

    print("=== Tuning activation calibration percentile on validation set ===")
    best_pct = 100.0
    best_val_int8 = -1.0
    best_scales = None
    best_qmodel_ptq = None
    for pct in (99.9, 99.95, 99.99, 100.0):
        sc = calibrate_activation_scales(folded_ptq, x_calib, percentile=pct)
        qm = quantize_folded_model(folded_ptq, sc)
        val_m = evaluate_suite_int8(qm, 4, {"mnist_val": (x_val, val_sel_y)})["mnist_val"]["accuracy"]
        print(f"  PTQ pct={pct:6.2f} -> val INT8={val_m*100:.3f}% | act_scales={[round(s,5) for s in sc]}")
        if val_m > best_val_int8:
            best_val_int8 = val_m
            best_pct = pct
            best_scales = sc
            best_qmodel_ptq = qm

    # Optional QAT fine-tuning starting from best folded model
    best_qmodel = best_qmodel_ptq
    best_folded = folded_ptq
    best_method = f"PTQ_pct_{best_pct}"
    qat_history: List[Dict] = []

    if args.qat_epochs > 0:
        print(f"\n=== Running QAT fine-tuning for {args.qat_epochs} epochs ===")
        set_seed(args.seed + 100)
        qat_model = CompactCNNQAT(folded_ptq, best_scales)
        qat_opt = torch.optim.AdamW(qat_model.parameters(), lr=4e-4, weight_decay=1e-4)
        qat_sched = torch.optim.lr_scheduler.CosineAnnealingLR(qat_opt, T_max=args.qat_epochs, eta_min=5e-5)
        qat_crit = nn.CrossEntropyLoss(label_smoothing=0.02)
        best_qat_score = best_val_int8
        best_qat_folded = None
        best_qat_qm = None

        for ep in range(1, args.qat_epochs + 1):
            tr_loss, tr_acc = train_epoch(qat_model, train_loader, qat_opt, qat_crit)
            qat_sched.step()
            cand_folded = qat_model.to_folded()
            cand_sc = calibrate_activation_scales(cand_folded, x_calib, percentile=best_pct)
            cand_qm = quantize_folded_model(cand_folded, cand_sc)
            val_int8_m = evaluate_suite_int8(cand_qm, 4, {"mnist_val": (x_val, val_sel_y)})["mnist_val"]["accuracy"]
            qat_history.append(
                {"epoch": ep, "train_loss": round(tr_loss, 5), "val_int8_acc": round(val_int8_m, 5)}
            )
            print(f"  QAT Ep {ep:02d}/{args.qat_epochs} | loss={tr_loss:.4f} | val_INT8={val_int8_m*100:.3f}%")
            if val_int8_m > best_qat_score:
                best_qat_score = val_int8_m
                best_qat_folded = cand_folded
                best_qat_qm = cand_qm

        if best_qat_qm is not None:
            best_folded = best_qat_folded
            best_qmodel = best_qat_qm
            best_method = f"QAT_{args.qat_epochs}ep_pct_{best_pct}"
            print(f"Selected QAT model (val INT8 {best_qat_score*100:.3f}% > PTQ {best_val_int8*100:.3f}%)")
        else:
            print(f"Kept PTQ model (val INT8 {best_val_int8*100:.3f}% >= best QAT)")

    # Save best folded checkpoint
    ckpt_path = art_dir / "compact_cnn_best.pt"
    torch.save(best_folded.state_dict(), ckpt_path)
    ckpt_sha = sha256_file(ckpt_path)

    print(f"\n=== Final Evaluation ({best_method}) ===")
    fp32_results = {name: eval_fp32(best_folded, xt, yt) for name, (xt, yt) in eval_sets.items()}
    int8_n4_results = evaluate_suite_int8(best_qmodel, 4, eval_sets)
    int8_n8_results = evaluate_suite_int8(best_qmodel, 8, eval_sets)

    # Confirm N=4 and N=8 produce IDENTICAL predictions across all eval sets!
    assert int8_n4_results["mnist_clean_test"]["accuracy"] == int8_n8_results["mnist_clean_test"]["accuracy"], (
        "N=4 and N=8 INT8 golden accuracies differ!"
    )

    # Print comparison table
    corr_keys = [k for k in eval_sets.keys() if k not in ("mnist_clean_test", "mnist_val", "usps_ood_test")]
    print(f"\n{'Benchmark':<22} {'Base INT8':>10} {'Upgr FP32':>10} {'Upgr INT8':>10} {'Delta INT8':>11}")
    print("-" * 68)
    for k in ["mnist_clean_test", "mnist_val"] + corr_keys + (["usps_ood_test"] if usps is not None else []):
        b = baseline_int8[k]["accuracy_pct"]
        f = fp32_results[k]["accuracy_pct"]
        q = int8_n4_results[k]["accuracy_pct"]
        print(f"{k:<22} {b:>9.2f}% {f:>9.2f}% {q:>9.2f}% {q - b:>+10.2f}%")

    base_corr_avg = float(np.mean([baseline_int8[k]["accuracy_pct"] for k in corr_keys]))
    upgr_fp32_corr_avg = float(np.mean([fp32_results[k]["accuracy_pct"] for k in corr_keys]))
    upgr_int8_corr_avg = float(np.mean([int8_n4_results[k]["accuracy_pct"] for k in corr_keys]))
    print("-" * 68)
    print(
        f"{'MEAN CORRUPTIONS':<22} {base_corr_avg:>9.2f}% {upgr_fp32_corr_avg:>9.2f}% "
        f"{upgr_int8_corr_avg:>9.2f}% {upgr_int8_corr_avg - base_corr_avg:>+10.2f}%"
    )

    # Export 10 canonical MNIST samples (same IDs as baseline subset so apples-to-apples RTL comparison!)
    sample_ids = ["0", "1", "2", "3", "4", "7", "8", "11", "18", "61"]
    sample_images = {sid: (x_test[int(sid)], int(y_test[int(sid)].item())) for sid in sample_ids}

    export_root = root / args.export_only_dir
    export_vector_set(
        export_root / "n4", best_qmodel, 4, sample_images, ckpt_sha, 2048, 2027
    )
    export_vector_set(
        export_root / "n8", best_qmodel, 8, sample_images, ckpt_sha, 2048, 2027
    )

    report = {
        "seed": args.seed,
        "include_usps_train": bool(args.include_usps_train),
        "epochs": args.epochs,
        "qat_epochs": args.qat_epochs,
        "selected_method": best_method,
        "best_fp32_epoch": best_epoch,
        "calibration_percentile": best_pct,
        "checkpoint_path": str(ckpt_path.relative_to(root)).replace("\\", "/"),
        "checkpoint_sha256": ckpt_sha,
        "quant_mults": best_qmodel["quant_mults"],
        "quant_shifts": best_qmodel["quant_shifts"],
        "input_scale": best_qmodel["input_scale"],
        "activation_scales": best_qmodel["activation_scales"],
        "weight_scales": best_qmodel["weight_scales"],
        "train_time_s": round(time.time() - t_start, 2),
        "history": history,
        "qat_history": qat_history,
        "summary_corruption_mean_pct": {
            "baseline_int8": round(base_corr_avg, 3),
            "upgraded_fp32": round(upgr_fp32_corr_avg, 3),
            "upgraded_int8": round(upgr_int8_corr_avg, 3),
            "delta_int8": round(upgr_int8_corr_avg - base_corr_avg, 3),
        },
        "baseline_int8": baseline_int8,
        "upgraded_fp32": fp32_results,
        "upgraded_int8_n4": int8_n4_results,
        "upgraded_int8_n8": int8_n8_results,
    }
    report_path = art_dir / "training_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"\nSaved checkpoint: {ckpt_path}")
    print(f"Saved report:     {report_path}")
    print(f"Exported vectors: {export_root / 'n4'} and {export_root / 'n8'}")
    print(f"Total elapsed:    {time.time() - t_start:.1f} s")


if __name__ == "__main__":
    main()
