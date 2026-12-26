#!/usr/bin/env python3
"""Compare static scores with a legacy search, from Black's perspective."""

import argparse
import csv
from pathlib import Path
import subprocess
import sys

import numpy as np

from stats import RECORD, STAGES


def metrics(x, y):
    """OLS with intercept: y = intercept + slope * x."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    dx, dy = x - x.mean(), y - y.mean()
    sx, sy = x.std(), y.std()
    covariance = np.mean(dx * dy)
    slope = covariance / sx**2 if sx else None
    return dict(positions=len(x), sd_x=sx, sd_y=sy,
                correlation=covariance / (sx * sy) if sx and sy else None,
                slope=slope, intercept=y.mean() - slope * x.mean() if sx else None,
                sign_agreement=np.mean(np.sign(x) == np.sign(y)),
                rmse=np.sqrt(np.mean((x - y)**2)))


def summarize(rows, probe, material, nnue):
    if not len(rows) or any(len(v) != len(rows) for v in (probe, material, nnue)):
        raise ValueError("inconsistent position counts")
    if any(int(r["index"]) != i or int(r["ply"]) != rows[i]["ply"] for i, r in enumerate(probe)):
        raise ValueError("probe position mismatch")
    ply = rows["ply"]
    sign = np.array([-1 if bytes(p)[0] & 1 else 1 for p in rows["position"]])
    scores = dict(material=material, legacy=np.array([int(r["static_black"]) for r in probe]),
                  nnue=nnue, search=sign * np.array([int(r["score"]) for r in probe]))
    valid = np.array([r["status"] == "ok" and int(r["depth"]) > 0 for r in probe])
    if not valid.any():
        raise ValueError("no normal search scores")
    for stage, mask in zip(STAGES, (ply >= 0, ply <= 40, (ply > 40) & (ply <= 100), ply > 100)):
        keep = valid & mask
        if not keep.any():
            continue
        for x, y in (("material", "search"), ("legacy", "search"), ("nnue", "search"),
                     ("nnue", "legacy")):
            for part in (["total"] if x == "material" else ["total", "positional"]):
                offset = material[keep] if part == "positional" else 0
                predictor = scores[x][keep] - offset
                material_corr = metrics(predictor, material[keep])["correlation"]
                yield dict(stage=stage, x=x, y=y, part=part, excluded=int(mask.sum()-keep.sum()),
                           x_material_correlation=material_corr, **metrics(predictor, scores[y][keep]-offset))


def evaluate(path, psv, weights, probe):
    rows = np.fromfile(path, dtype=RECORD)
    features = subprocess.check_output([psv, "features", path])
    material = np.frombuffer(features, dtype=np.int32).reshape(-1, 80)[:, 76]
    nnue = np.fromstring(subprocess.check_output([psv, "evaluate", path, weights]), sep=" ")
    return list(summarize(rows, probe, material, nnue))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--legacy", required=True)
    parser.add_argument("--legacy-weights", default="eval.bin")
    parser.add_argument("--psv", required=True)
    parser.add_argument("--nnue-weights", required=True)
    parser.add_argument("--depth", type=int, default=7)
    parser.add_argument("--nodes", type=int, default=16000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    try:
        data = subprocess.check_output([args.legacy, "--probe", args.input, "--weights",
                                        args.legacy_weights, "--depth", str(args.depth),
                                        "--nodes", str(args.nodes), "--seed", str(args.seed)], text=True)
        probe = list(csv.DictReader(data.splitlines(), delimiter="\t"))
        rows = evaluate(args.input, args.psv, args.nnue_weights, probe)
        writer = csv.DictWriter(sys.stdout, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
