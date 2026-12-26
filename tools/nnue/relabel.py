#!/usr/bin/env python3
"""Re-search a ply range in a PSV file, preserving positions, order and outcomes."""

import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import csv
import math
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from stats import RECORD

BLOCK = 8192


def probe_command(args, path, offset):
    return [args.data_tool, "--probe", path, "--weights", args.weights,
            "--nodes", str(args.nodes), "--depth", str(args.depth),
            "--seed", str((args.seed + offset) % (2**31))]


def apply_result(args, row, result, counts, number):
    depth = int(result["depth"])
    counts["reached"] += int(depth >= args.depth)
    if result["status"] in ("mate", "terminal", "declare"):
        counts["skipped"] += 1
        return
    score, move = int(result["score"]), int(result["move16"])
    if result["status"] != "ok" or depth < 1 or not -32768 <= score <= 32767 or not 0 < move <= 65535:
        raise ValueError(f"invalid probe result at record {number}")
    counts["updated"] += 1
    counts["move_changes"] += int(move != row["move"])
    counts["absolute_change"] += abs(score - int(row["score"]))
    row["score"], row["move"] = score, move


def budgeted(args, output, total):
    """Keep the longest input prefix within the cumulative search CPU budget."""
    counts = Counter()
    limit = args.search_seconds * 1000
    with args.input.open("rb") as source, output.open("xb") as dest, \
            subprocess.Popen(probe_command(args, args.input, 0), stdout=subprocess.PIPE,
                             text=True) as process:
        try:
            reader = csv.DictReader(process.stdout, delimiter="\t")
            fields = {"index", "ply", "depth", "move16", "status", "score", "cpu_ms"}
            if not fields.issubset(reader.fieldnames or []):
                raise ValueError("incomplete probe header")
            for i, result in enumerate(reader):
                if any(result[key] is None for key in fields):
                    raise ValueError(f"incomplete probe row at record {i + 1}")
                row = np.frombuffer(bytearray(source.read(RECORD.itemsize)), dtype=RECORD)
                if len(row) != 1 or int(result["index"]) != i or int(result["ply"]) != row[0]["ply"]:
                    raise ValueError(f"probe mismatch at record {i + 1}")
                elapsed = float(result.get("cpu_ms", "nan"))
                if not math.isfinite(elapsed) or elapsed < 0:
                    raise ValueError(f"invalid CPU time at record {i + 1}")
                if counts["cpu_ms"] + elapsed > limit:
                    counts["limited"] = 1
                    break
                counts["cpu_ms"] += elapsed
                counts["positions"] += 1
                counts["selected"] += 1
                apply_result(args, row[0], result, counts, i + 1)
                dest.write(row.tobytes())
                if (i + 1) % BLOCK == 0:
                    print(f"{i + 1:,} records, {counts['cpu_ms']/1000:.3f} CPU seconds", flush=True)
            else:
                if process.wait() or counts["positions"] != total or source.read(1):
                    raise ValueError("incomplete probe output or changed input")
        finally:
            if process.poll() is None:
                process.terminate()
    return counts


def relabel_block(args, directory, offset, data):
    rows = np.frombuffer(data, dtype=RECORD).copy()
    selected = np.flatnonzero((rows["ply"] >= args.min_ply) & (rows["ply"] <= args.max_ply))
    counts = Counter(positions=len(rows), selected=len(selected))
    if not len(selected):
        return data, counts
    path = directory / f"{offset}.psv"
    rows[selected].tofile(path)
    output = subprocess.check_output(probe_command(args, path, offset), text=True)
    path.unlink()
    reader = csv.DictReader(output.splitlines(), delimiter="\t")
    if "move16" not in (reader.fieldnames or []):
        raise ValueError("rebuild sunfish_gensfen with move16 support")
    for idx, i in enumerate(selected):
        result = next(reader, None)
        if not result or int(result["index"]) != idx or int(result["ply"]) != rows[i]["ply"]:
            raise ValueError(f"probe mismatch at record {offset + i + 1}")
        apply_result(args, rows[i], result, counts, offset + i + 1)
    if next(reader, None) is not None:
        raise ValueError("unexpected extra probe result")
    return rows.tobytes(), counts


def relabel_all(args, directory, output, total):
    counts = Counter()
    with args.input.open("rb") as source, output.open("xb") as dest, \
            ThreadPoolExecutor(max_workers=args.workers) as pool:
        # Bound queued data and commit blocks in input order regardless of worker speed.
        pending = deque()
        offset = 0
        while pending or offset < total:
            while offset < total and len(pending) < 2 * args.workers:
                n = min(BLOCK, total - offset)
                data = source.read(n * RECORD.itemsize)
                if len(data) != n * RECORD.itemsize:
                    raise ValueError("input truncated during processing")
                pending.append(pool.submit(relabel_block, args, directory, offset, data))
                offset += n
            data, stats = pending.popleft().result()
            dest.write(data)
            counts.update(stats)
            print(f"{counts['positions']:,}/{total:,} records, {counts['updated']:,} updated", flush=True)
        if source.read(1):
            raise ValueError("input grew during processing")
    return counts


def relabel(args):
    if args.output.exists():
        raise ValueError("choose a new output file")
    size = args.input.stat().st_size
    if not size or size % RECORD.itemsize:
        raise ValueError("expected nonempty 40-byte PSV records")
    total = size // RECORD.itemsize
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        directory = Path(tmp)
        output = directory / "output.psv"
        if getattr(args, "search_seconds", None) is not None:
            if not math.isfinite(args.search_seconds) or args.search_seconds <= 0:
                raise ValueError("search seconds must be finite and positive")
            if args.workers != 1 or (args.min_ply, args.max_ply) != (0, 65535):
                raise ValueError("search budget requires one worker and all plies")
            counts = budgeted(args, output, total)
        else:
            counts = relabel_all(args, directory, output, total)
        if not counts["updated"]:
            raise ValueError("no eligible positions to update")
        # Publish the completed file only if the target still does not exist.
        os.link(output, args.output)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--data-tool", default="out/build/teacher/sunfish_gensfen")
    parser.add_argument("--weights", default="eval.bin")
    parser.add_argument("--min-ply", type=int)
    parser.add_argument("--max-ply", type=int)
    parser.add_argument("--depth", type=int, default=7)
    parser.add_argument("--nodes", type=int, default=10000, help="0 means unlimited")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--search-seconds", type=float,
                        help="retain the prefix within this search CPU budget (all plies, one worker)")
    args = parser.parse_args()
    if args.min_ply is None:
        args.min_ply = 1 if args.search_seconds is None else 0
    if args.max_ply is None:
        args.max_ply = 40 if args.search_seconds is None else 65535
    if not 0 <= args.min_ply <= args.max_ply <= 65535:
        parser.error("expected 0 <= min-ply <= max-ply <= 65535")
    if not 1 <= args.depth <= 63 or not 0 <= args.nodes < 2**31 or not 0 <= args.seed < 2**31:
        parser.error("invalid depth, node limit or seed")
    if args.workers < 1:
        parser.error("workers must be positive")
    try:
        c = relabel(args)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        parser.error(str(error))
    if args.search_seconds is not None:
        reason = "budget reached" if c["limited"] else "input exhausted"
        print(f"Search CPU seconds: {c['cpu_ms']/1000:.6f} ({reason})")
    print(f"Selected {c['selected']:,}, reached depth {args.depth} on {c['reached']:,}, "
          f"skipped {c['skipped']:,}, updated {c['updated']:,}, changed move on {c['move_changes']:,}, "
          f"mean absolute score change {c['absolute_change']/c['updated']:.2f}")


if __name__ == "__main__":
    main()
