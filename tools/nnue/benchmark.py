#!/usr/bin/env python3
"""Compare two evaluator builds on the same PSV positions with a time or node cap."""

import argparse
import csv
import io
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


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def transitions(group):
    counts = {}
    for row in group:
        previous = None
        for entry in row["iterations"].strip(",").split(","):
            if not entry:
                continue
            number, move = entry.split(":")
            depth = int(number)
            if previous and previous[0] + 1 == depth:
                pair = counts.setdefault(depth, [0, 0])
                pair[0] += 1
                pair[1] += move != previous[1]
            previous = depth, move
    return counts


def diagnostics(group, nodes):
    def total(key):
        return sum(int(row[key]) for row in group)

    changes = transitions(group)
    attempts = total("asp_attempts")
    return dict(qnode_rate=ratio(total("qnodes"), nodes),
                null_attempts=total("null_attempts"),
                null_cut_rate=ratio(total("null_cuts"), total("null_attempts")),
                lmr_attempts=total("lmr_attempts"),
                lmr_research_rate=ratio(total("lmr_researches"), total("lmr_attempts")),
                asp_attempts=attempts, asp_high_rate=ratio(total("asp_high"), attempts),
                asp_low_rate=ratio(total("asp_low"), attempts),
                move_change_rate=ratio(sum(v[1] for v in changes.values()),
                                       sum(v[0] for v in changes.values())))


def write_depths(builds, stream):
    writer = csv.writer(stream)
    writer.writerow(["engine", "depth", "pairs", "changed", "change_rate"])
    for name, results in builds.items():
        if "iterations" not in results[0]:
            raise ValueError("--by-depth requires SUNFISH_SEARCH_DIAGNOSTICS=ON")
        for depth, (pairs, changed) in sorted(transitions(results).items()):
            writer.writerow([name, depth, pairs, changed, changed / pairs])


def summarize(rows, builds):
    for name, results in builds.items():
        if len(results) != len(rows) or any(int(r["index"]) != i or int(r["ply"]) != rows[i]["ply"]
                                            for i, r in enumerate(results)):
            raise ValueError(f"{name}: unexpected probe results")
    legacy, nnue = builds["legacy"], builds["nnue"]
    if ("iterations" in legacy[0]) != ("iterations" in nnue[0]):
        raise ValueError("both builds must use the same SUNFISH_SEARCH_DIAGNOSTICS setting")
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
                       paired=len(paired), move_agreement=same / len(paired) if paired else None,
                       **(diagnostics(group, nodes) if "iterations" in group[0] else {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--legacy", default="out/build/teacher/sunfish_gensfen")
    parser.add_argument("--nnue", default="out/build/nnue-half-kp/sunfish_gensfen")
    parser.add_argument("--legacy-weights", default="eval.bin")
    parser.add_argument("--nnue-weights", required=True)
    parser.add_argument("--per-stage", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--by-depth", type=Path, help="write move changes by completed depth to a new CSV")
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
        if args.by_depth:
            stream = io.StringIO()
            write_depths(builds, stream)
            with args.by_depth.open("x", newline="") as output:
                output.write(stream.getvalue())
        writer = csv.DictWriter(sys.stdout, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
