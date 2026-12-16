#!/usr/bin/env python3
"""Compare teacher search budgets on a fixed, stratified sample of PSV positions."""

import argparse
import csv
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

from stats import RECORD, STAGES


def sample(source, per_stage, seed):
    """Retain the lowest random keys per stage, with bounded memory."""
    rng = np.random.default_rng(seed)
    groups = [(np.empty(0), np.empty(0, dtype=RECORD)) for _ in range(3)]
    with source.open("rb") as stream:
        while block := stream.read(65536 * RECORD.itemsize):
            if len(block) % RECORD.itemsize:
                raise ValueError(f"{source}: truncated PSV record")
            rows = np.frombuffer(block, dtype=RECORD)
            keys = rng.random(len(rows))
            ply = rows["ply"]
            for i, mask in enumerate((ply <= 40, (ply > 40) & (ply <= 100), ply > 100)):
                previous, saved = groups[i]
                scores = np.concatenate((previous, keys[mask]))
                positions = np.concatenate((saved, rows[mask]))
                if len(scores) > per_stage:
                    keep = np.argpartition(scores, per_stage - 1)[:per_stage]
                    scores, positions = scores[keep], positions[keep]
                groups[i] = scores, positions
    for name, (_, rows) in zip(STAGES[1:], groups):
        if len(rows) < per_stage:
            raise ValueError(f"stage {name} has only {len(rows)} records, need {per_stage}")
    selected = np.concatenate([rows[np.argsort(keys)] for keys, rows in groups])
    if len(np.unique(selected["position"])) != len(selected):
        raise ValueError("sample contains duplicate positions, run prepare.py first")
    return selected


def probe(args, path, sample_rows, depth, nodes):
    command = [args.data_tool, "--probe", str(path), "--weights", args.weights,
               "--depth", str(depth), "--nodes", str(nodes), "--seed", str(args.seed)]
    data = subprocess.check_output(command, text=True)
    rows = list(csv.DictReader(data.splitlines(), delimiter="\t"))
    if len(rows) != len(sample_rows) or any(int(row["index"]) != i or
                                          int(row["ply"]) != sample_rows[i]["ply"]
                                          for i, row in enumerate(rows)):
        raise ValueError("search results do not match sampled positions")
    return rows


def summarize(runs, per_stage):
    ref_depth = max(depth for depth, _ in runs)
    reference = runs[ref_depth, 0]
    # Use the same non-mating positions for every score and move comparison.
    common = [all(run[i]["status"] == "ok" for run in runs.values())
              and int(row["depth"]) == ref_depth for i, row in enumerate(reference)]
    for (depth, limit), rows in runs.items():
        for j, stage in enumerate(STAGES):
            indices = range(len(rows)) if j == 0 else range((j - 1) * per_stage, j * per_stage)
            depths = [int(rows[i]["depth"]) for i in indices]
            paired = [i for i in indices if common[i]]
            errors = [abs(int(rows[i]["score"]) - int(reference[i]["score"])) for i in paired]
            moves = sum(rows[i]["move"] == reference[i]["move"] for i in paired)
            yield dict(depth=depth, node_limit=limit, stage=stage, positions=len(indices),
                       reached=sum(d >= depth for d in depths), mean_depth=np.mean(depths),
                       mate_or_terminal=sum(rows[i]["status"] != "ok" for i in indices),
                       mean_nodes=np.mean([int(rows[i]["nodes"]) for i in indices]),
                       mean_cpu_ms=np.mean([float(rows[i]["cpu_ms"]) for i in indices]),
                       mean_wall_ms=np.mean([float(rows[i]["wall_ms"]) for i in indices]),
                       reference_depth=ref_depth, paired=len(paired),
                       move_agreement=moves / len(paired) if paired else None,
                       score_mae=np.mean(errors) if paired else None,
                       score_p90=np.percentile(errors, 90) if paired else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="deduplicated PSV file")
    parser.add_argument("--data-tool", default="out/build/teacher/sunfish_gensfen")
    parser.add_argument("--weights", default="eval.bin")
    parser.add_argument("--per-stage", type=int, default=128)
    parser.add_argument("--depths", nargs="+", type=int, default=[3, 5, 7])
    parser.add_argument("--nodes", nargs="+", type=int, default=[1500, 10000, 0],
                        help="node limits, 0 means unlimited. Always probe deepest depth without a limit.")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.per_stage < 1 or not 0 <= args.seed <= 2147483647:
        parser.error("invalid sample size or seed")
    if not all(1 <= d < 64 for d in args.depths) or not all(0 <= n <= 2147483647 for n in args.nodes):
        parser.error("depth must be 1..63 and node limits must be in 0..2147483647")
    settings = dict.fromkeys((d, n) for n in args.nodes for d in args.depths)
    settings[max(args.depths), 0] = None
    try:
        selected = sample(args.input, args.per_stage, args.seed)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.psv"
            selected.tofile(path)
            runs = {}
            for depth, limit in settings:
                print(f"Searching {len(selected)} positions at depth {depth}, "
                      f"nodes={limit or 'unlimited'}", file=sys.stderr)
                runs[depth, limit] = probe(args, path, selected, depth, limit)
        results = list(summarize(runs, args.per_stage))
        writer = csv.DictWriter(sys.stdout, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
