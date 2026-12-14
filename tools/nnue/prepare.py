#!/usr/bin/env python3
"""Shuffle and split PSV files with a disk-backed index of unique positions."""

import argparse
from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import tempfile


def records(paths, seed):
    for path in paths:
        with path.open("rb") as stream:
            while block := stream.read(40 * 16384):
                if len(block) % 40:
                    raise ValueError(f"{path}: truncated PSV record")
                for offset in range(0, len(block), 40):
                    position = block[offset:offset + 32]
                    labels = block[offset + 32:offset + 40]
                    if labels[6] not in (0, 1, 255):
                        raise ValueError(f"{path}: invalid result")
                    key = hashlib.blake2b(position, key=seed, digest_size=8).digest()
                    yield key, position, labels


def prepare(paths, train, validation, fraction, seed):
    if train.resolve() == validation.resolve() or train.exists() or validation.exists():
        raise ValueError("choose two distinct, new output files")
    train.parent.mkdir(parents=True, exist_ok=True)
    validation.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=train.parent) as tmp, closing(
            sqlite3.connect(str(Path(tmp) / "positions.db"))) as db:
        # The database is disposable. Ordering by the seeded hash shuffles
        # without sorting in RAM. Compare all 32 bytes even on hash collisions.
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA cache_size=-65536")
        db.execute("CREATE TABLE samples (hash BLOB, pos BLOB, labels BLOB, "
                   "PRIMARY KEY(hash, pos)) WITHOUT ROWID")
        db.executemany("INSERT OR IGNORE INTO samples VALUES (?, ?, ?)",
                       records(paths, str(seed).encode()))
        size = db.total_changes
        if size < 2:
            raise ValueError("need at least two distinct positions")
        split = max(1, min(size - 1, round(size * fraction)))
        with train.open("xb") as training, validation.open("xb") as held_out:
            for i, (position, labels) in enumerate(db.execute(
                    "SELECT pos, labels FROM samples ORDER BY hash, pos")):
                (held_out if i < split else training).write(position + labels)
        print(f"{size - split:,} training and {split:,} validation positions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--validation-fraction", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if not 0 < args.validation_fraction < 1:
        parser.error("--validation-fraction must be between zero and one")
    try:
        prepare(args.inputs, args.train, args.validation, args.validation_fraction, args.seed)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
