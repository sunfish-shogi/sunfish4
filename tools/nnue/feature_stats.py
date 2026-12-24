#!/usr/bin/env python3
"""Count mirrored HalfKP feature activations and measure coverage on held-out positions."""

import argparse
import csv
from pathlib import Path
import subprocess
import sys

import numpy as np

from network import MODELS
from stats import STAGES

FEATURES = MODELS["MIRRORED_HALF_KP"].features


def blocks(tool, path):
    size = path.stat().st_size
    if not size or size % 40:
        raise ValueError(f"{path}: expected complete 40-byte records")
    remaining = size // 40
    with subprocess.Popen([tool, "features", path], stdout=subprocess.PIPE) as proc:
        while remaining:
            count = min(remaining, 8192)
            data = proc.stdout.read(count * 80 * 4)
            if len(data) != count * 80 * 4:
                raise ValueError(f"{path}: incomplete feature stream")
            rows = np.frombuffer(data, dtype=np.int32).reshape(count, 80)
            ids = rows[:, :76]
            if ids.min() < 0 or ids.max() >= FEATURES:
                raise ValueError(f"{path}: unexpected HalfKP feature index")
            yield ids, rows[:, 79]
            remaining -= count
        if proc.stdout.read(1) or proc.wait():
            raise ValueError(f"{path}: failed to decode PSV data")


def analyze(tool, train, test, threshold):
    counts = np.zeros(FEATURES, dtype=np.int64)
    for ids, _ in blocks(tool, train):
        counts += np.bincount(ids.ravel(), minlength=FEATURES)
    # Count activations in both perspectives, including repeated rows.
    totals = np.zeros((4, 5), dtype=np.int64)
    for ids, ply in blocks(tool, test):
        freq = counts[ids]
        unseen = (freq == 0).sum(axis=1)
        rare = (freq < threshold).sum(axis=1)
        for i, mask in enumerate((ply >= 0, ply <= 40, (ply > 40) & (ply <= 100), ply > 100)):
            totals[i] += (mask.sum(), unseen[mask].sum(), np.count_nonzero(unseen[mask]),
                          rare[mask].sum(), np.count_nonzero(rare[mask]))
    for stage, (positions, unseen, affected, rare, low) in zip(STAGES, totals):
        if positions:
            yield dict(stage=stage, training_positions=counts.sum() // 76,
                       active_rows=np.count_nonzero(counts), threshold=threshold,
                       rows_at_threshold=np.count_nonzero(counts >= threshold),
                       test_positions=positions, test_activations=positions * 76,
                       unseen_activations=unseen, positions_with_unseen=affected,
                       below_threshold_activations=rare, positions_below_threshold=low)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--test", type=Path, required=True)
    parser.add_argument("--data-tool", default="out/build/nnue-half-kp/sunfish_psv")
    parser.add_argument("--threshold", type=int, default=100)
    args = parser.parse_args()
    if args.threshold < 1:
        parser.error("threshold must be positive")
    try:
        results = list(analyze(args.data_tool, args.train, args.test, args.threshold))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    writer = csv.DictWriter(sys.stdout, fieldnames=results[0].keys())
    writer.writeheader()
    writer.writerows(results)


if __name__ == "__main__":
    main()
