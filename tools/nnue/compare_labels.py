#!/usr/bin/env python3
"""Compare two aligned PSV teacher datasets without loading them into RAM."""

import argparse
from collections import Counter
import csv
from pathlib import Path
import sys

import numpy as np

from stats import RECORD, STAGES


def compare_labels(first, second, block=65536):
    size = first.stat().st_size
    if not size or size % RECORD.itemsize or size != second.stat().st_size:
        raise ValueError("expected two equally sized, non-empty files of 40-byte PSV records")
    totals = [Counter() for _ in STAGES]
    with first.open("rb") as a, second.open("rb") as b:
        total = size // RECORD.itemsize
        for offset in range(0, total, block):
            n = min(block, total - offset)
            x, y = (np.fromfile(f, dtype=RECORD, count=n) for f in (a, b))
            if len(x) != n or len(y) != n:
                raise ValueError("input truncated during comparison")
            for key in ("position", "ply", "result", "padding"):
                mismatch = np.flatnonzero(x[key] != y[key])
                if len(mismatch):
                    raise ValueError(f"{key} mismatch at record {offset + mismatch[0] + 1}")
            delta = np.abs(x["score"].astype(np.int32) - y["score"])
            changes = x["move"] != y["move"]
            ply = x["ply"]
            masks = (slice(None), ply <= 40, (ply > 40) & (ply <= 100), ply > 100)
            for counts, mask in zip(totals, masks):
                diff = delta[mask]
                counts.update(positions=len(diff), move_changes=np.count_nonzero(changes[mask]),
                              score_changes=np.count_nonzero(diff), absolute=int(diff.sum()))
        if a.read(1) or b.read(1):
            raise ValueError("input grew during comparison")
    for stage, counts in zip(STAGES, totals):
        if counts["positions"]:
            counts["mean_absolute_change"] = counts.pop("absolute") / counts["positions"]
            yield dict(stage=stage, **counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args()
    try:
        rows = list(compare_labels(args.first, args.second))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    writer = csv.DictWriter(sys.stdout, fieldnames=rows[0])
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    main()
