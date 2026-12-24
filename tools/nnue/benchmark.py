#!/usr/bin/env python3
"""Compare two evaluator builds on the same PSV positions with a time or node cap."""

import argparse
import csv
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

from depth import sample
from stats import STAGES


def measure(tool, weights, path, args):
    command = [tool, "--probe", path, "--weights", weights, "--depth", "63",
               "--seed", str(args.seed), "--nodes", str(args.nodes or 0), "--check-updates"]
    if args.ms:
        command += ["--probe-ms", str(args.ms)]
    data = subprocess.check_output(command, text=True)
    return list(csv.DictReader(data.splitlines(), delimiter="\t"))


def summarize(rows, builds):
    for name, results in builds.items():
        if len(results) != len(rows) or any(int(r["index"]) != i or int(r["ply"]) != rows[i]["ply"]
                                            for i, r in enumerate(results)):
            raise ValueError(f"{name}: unexpected probe results")
    legacy, nnue = builds["legacy"], builds["nnue"]
    if any(a["checked"] != b["checked"] for a, b in zip(legacy, nnue)):
        raise ValueError("different number of moves checked")
    ply = rows["ply"]
    masks = [ply >= 0, ply <= 40, (ply > 40) & (ply <= 100), ply > 100]
    for stage, mask in zip(STAGES, masks):
        indices = np.flatnonzero(mask)
        paired = [i for i in indices if legacy[i]["status"] == nnue[i]["status"] == "ok"]
        same = sum(legacy[i]["move"] == nnue[i]["move"] for i in paired)
        for name, results in builds.items():
            group = [results[i] for i in indices]
            nodes = sum(int(r["nodes"]) for r in group)
            ms = sum(float(r["wall_ms"]) for r in group)
            scores = np.array([int(r["static_black"]) for r in group])
            yield dict(stage=stage, engine=name, positions=len(group),
                       checked=sum(int(r["checked"]) for r in group),
                       nps=round(nodes * 1000 / ms) if ms else None,
                       mean_nodes=nodes / len(group), mean_ms=ms / len(group),
                       mean_depth=np.mean([int(r["depth"]) for r in group]),
                       static_mean=np.mean(scores), static_sd=np.std(scores),
                       paired=len(paired), move_agreement=same / len(paired) if paired else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--legacy", default="out/build/teacher/sunfish_gensfen")
    parser.add_argument("--nnue", default="out/build/nnue-half-kp/sunfish_gensfen")
    parser.add_argument("--legacy-weights", default="eval.bin")
    parser.add_argument("--nnue-weights", required=True)
    parser.add_argument("--per-stage", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    budget = parser.add_mutually_exclusive_group(required=True)
    budget.add_argument("--ms", type=int)
    budget.add_argument("--nodes", type=int)
    args = parser.parse_args()
    if min(args.per_stage, args.ms or args.nodes or 0) < 1 or args.seed < 0:
        parser.error("budget and sample size must be positive and seed nonnegative")
    try:
        rows = sample(args.input, args.per_stage, args.seed)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.psv"
            rows.tofile(path)
            builds = {name: measure(getattr(args, name), getattr(args, name + "_weights"), path, args)
                      for name in ("legacy", "nnue")}
        results = list(summarize(rows, builds))
        writer = csv.DictWriter(sys.stdout, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
