#!/usr/bin/env python3
"""Summarize 40-byte PSV labels, including exact position duplicates."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile

import numpy as np


RECORD = np.dtype([("position", "V32"), ("score", "<i2"), ("move", "<u2"),
                   ("ply", "<u2"), ("result", "i1"), ("padding", "u1")])
STAGES = ("all", "1-40", "41-100", "101+")


def quantiles(counts):
    """Linearly interpolated percentiles using a bounded integer histogram."""
    end = np.cumsum(counts)
    ranks = (end[-1] - 1) * np.array([0, 0.1, 0.5, 0.9, 1])
    lower = np.searchsorted(end, np.floor(ranks), side="right")
    upper = np.searchsorted(end, np.ceil(ranks), side="right")
    values = lower + (upper - lower) * (ranks % 1)
    return dict(zip(("min", "p10", "median", "p90", "max"), values.tolist()))


class Group:
    def __init__(self):
        self.plies = np.zeros(65536, dtype=np.int64)
        self.magnitudes = np.zeros(32769, dtype=np.int64)
        self.turns = np.zeros(2, dtype=np.int64)
        self.scores = np.zeros(2, dtype=np.int64)
        self.results = np.zeros(3, dtype=np.int64)

    def add(self, rows):
        if not len(rows):
            return
        white = rows.view("u1").reshape(-1, RECORD.itemsize)[:, 0] & 1
        score = rows["score"].astype(np.int32)
        # PSV stores both score and result from the side to move.
        result = rows["result"] * (1 - 2 * white.astype(np.int32))
        self.results += np.bincount(result + 1, minlength=3)
        self.turns += np.bincount(white, minlength=2)
        self.scores[0] += score[white == 0].sum()
        self.scores[1] -= score[white == 1].sum()
        self.plies += np.bincount(rows["ply"], minlength=len(self.plies))
        self.magnitudes += np.bincount(np.abs(score), minlength=len(self.magnitudes))

    def summary(self):
        n = int(self.turns.sum())
        if not n:
            return None
        by_turn = {}
        for side, count, total in zip(("black", "white"), self.turns, self.scores):
            by_turn[side] = dict(positions=int(count), mean_black_score=float(total/count) if count else None)
        losses, draws, wins = self.results.tolist()
        return dict(positions=n, ply=quantiles(self.plies), abs_score=quantiles(self.magnitudes),
                    mean_black_score=float(self.scores.sum()/n), by_turn=by_turn,
                    black_wins=wins, draws=draws, white_wins=losses)


def analyze(paths, duplicates=True, temp_dir=None, by_ply=None):
    if by_ply is not None and (not duplicates or not 1 <= by_ply <= 65535):
        raise ValueError("--by-ply needs a limit in [1, 65535] and duplicate counting")
    groups = {stage: Group() for stage in STAGES}
    with tempfile.TemporaryDirectory(dir=temp_dir) as tmp, closing(
            sqlite3.connect(str(Path(tmp) / "unique.db") if duplicates else ":memory:")) as db:
        if duplicates:
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("PRAGMA cache_size=-65536")
            db.execute("CREATE TABLE unique_pos (pos BLOB PRIMARY KEY) WITHOUT ROWID")
        if by_ply:
            db.execute("CREATE TABLE visits (ply INTEGER, pos BLOB, hits INTEGER, "
                       "PRIMARY KEY (ply, pos)) WITHOUT ROWID")
        for path in paths:
            with path.open("rb") as stream:
                while block := stream.read(RECORD.itemsize * 65536):
                    if len(block) % RECORD.itemsize:
                        raise ValueError(f"{path}: truncated PSV record")
                    rows = np.frombuffer(block, dtype=RECORD)
                    if np.any((rows["result"] < -1) | (rows["result"] > 1)):
                        raise ValueError(f"{path}: invalid result")
                    if duplicates:
                        db.executemany("INSERT OR IGNORE INTO unique_pos VALUES (?)",
                                       ((pos,) for pos in rows["position"].tolist()))
                    ply = rows["ply"]
                    if by_ply:
                        early = rows[ply <= by_ply]
                        db.executemany("INSERT INTO visits VALUES (?, ?, 1) "
                                       "ON CONFLICT (ply, pos) DO UPDATE SET hits=hits+1",
                                       zip(early["ply"].tolist(), early["position"].tolist()))
                    groups["all"].add(rows)
                    groups["1-40"].add(rows[ply <= 40])
                    groups["41-100"].add(rows[(ply > 40) & (ply <= 100)])
                    groups["101+"].add(rows[ply > 100])
        result = {name: group.summary() for name, group in groups.items()}
        if not result["all"]:
            raise ValueError("no positions")
        if duplicates:
            n = result["all"]["positions"]
            unique = db.execute("SELECT count(*) FROM unique_pos").fetchone()[0] if by_ply else db.total_changes
            result["all"].update(unique=unique, duplicates=n-unique, duplicate_rate=(n-unique)/n)
        if by_ply:
            rows = db.execute("SELECT ply, sum(hits), count(*), max(hits) "
                              "FROM visits GROUP BY ply ORDER BY ply")
            result["by_ply"] = [dict(ply=ply, positions=n, unique=u, most_frequent=top,
                                     duplicate_rate=(n-u)/n) for ply, n, u, top in rows]
        return result


def print_summary(result):
    overall = result["all"]
    if "unique" in overall:
        print(f"{overall['unique']:,} unique, {overall['duplicates']:,} duplicates "
              f"({overall['duplicate_rate']:.2%})")
    print("Stage    Positions    Black W/D/L (positions)    Ply p10/50/90    |Score| p10/50/90"
          "    Mean Black score (Black/White to move)")
    for label in STAGES:
        row = result[label]
        if row is None:
            continue
        wdl = f"{row['black_wins']}/{row['draws']}/{row['white_wins']}"
        percentiles = ["/".join(f"{row[name][key]:g}" for key in ("p10", "median", "p90"))
                       for name in ("ply", "abs_score")]
        means = [side["mean_black_score"] for side in row["by_turn"].values()]
        turns = "/".join("-" if value is None else f"{value:.1f}" for value in means)
        print(f"{label:<7} {row['positions']:>10,}    {wdl:<25}  {percentiles[0]:<15}  "
              f"{percentiles[1]:<19}  {turns}")

    if "by_ply" in result:
        print("Ply    Positions      Unique    Duplicates     Most frequent (count)")
        for row in result["by_ply"]:
            print(f"{row['ply']:>3} {row['positions']:>12,} {row['unique']:>11,} "
                  f"{row['duplicate_rate']:>13.2%} {row['most_frequent']:>10,}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--skip-duplicates", action="store_true", help="skip the temporary disk index")
    parser.add_argument("--by-ply", type=int, metavar="N", help="count unique positions per ply through N")
    parser.add_argument("--temp-dir", type=Path)
    args = parser.parse_args()
    try:
        result = analyze(args.inputs, not args.skip_duplicates, args.temp_dir, args.by_ply)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print_summary(result)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
