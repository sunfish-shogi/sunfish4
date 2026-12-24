#!/usr/bin/env python3
"""Shuffle and split PSV files with a disk-backed index of unique positions."""

import argparse
from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import tempfile


def records(paths, seed, limit=None):
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    remaining = limit
    for path in paths:
        with path.open("rb") as stream:
            while True:
                n = 16384 if remaining is None else min(16384, remaining)
                block = stream.read(40 * n)
                if not block:
                    break
                if len(block) % 40:
                    raise ValueError(f"{path}: truncated PSV record")
                for offset in range(0, len(block), 40):
                    position = block[offset:offset + 32]
                    labels = block[offset + 32:offset + 40]
                    if labels[6] not in (0, 1, 255):
                        raise ValueError(f"{path}: invalid result")
                    key = hashlib.blake2b(position, key=seed, digest_size=8).digest()
                    yield key, position, labels
                if remaining is not None:
                    remaining -= len(block) // 40
                    if not remaining:
                        return
    if remaining:
        raise ValueError(f"requested {limit:,} raw positions, found only {limit - remaining:,}")


def prepare(paths, train, validation, fraction, seed, holdout=None, exclude=None, limit=None, cache_mib=64):
    if cache_mib < 1:
        raise ValueError("cache size must be positive")
    if exclude:
        if validation or holdout or train.exists():
            raise ValueError("--exclude requires only a new --train output")
    elif validation is None:
        raise ValueError("--validation is required unless using --exclude")
    elif train.resolve() == validation.resolve() or train.exists() or validation.exists():
        raise ValueError("choose two distinct, new output files")
    train.parent.mkdir(parents=True, exist_ok=True)
    if validation:
        validation.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=train.parent) as tmp, closing(
            sqlite3.connect(str(Path(tmp) / "positions.db"))) as db:
        # The database is disposable. Ordering by the seeded hash shuffles
        # without sorting in RAM. Compare all 32 bytes even on hash collisions.
        db.execute("PRAGMA journal_mode=OFF")
        db.execute(f"PRAGMA cache_size=-{int(cache_mib) * 1024}")
        db.execute("CREATE TABLE samples (hash BLOB, pos BLOB, labels BLOB, held_out INTEGER, "
                   "PRIMARY KEY(hash, pos)) WITHOUT ROWID")
        key = str(seed).encode()
        if exclude:
            # Reserve previous validation and test positions before importing a larger corpus.
            db.executemany("INSERT OR IGNORE INTO samples VALUES (?, ?, ?, 1)", records(exclude, key))
        reserved = db.total_changes
        db.executemany("INSERT OR IGNORE INTO samples VALUES (?, ?, ?, 0)", records(paths, key, limit))
        size = db.total_changes - reserved
        if exclude:
            if not size:
                raise ValueError("no distinct training positions remain")
            with train.open("xb") as training:
                for position, labels in db.execute(
                        "SELECT pos, labels FROM samples WHERE held_out=0 ORDER BY hash, pos"):
                    training.write(position + labels)
            print(f"{size:,} training positions after excluding {reserved:,} reserved positions")
            return
        if holdout:
            # Keep shared openings in training. A held-out game can contribute
            # only positions absent from the entire training corpus.
            db.executemany("INSERT OR IGNORE INTO samples VALUES (?, ?, ?, 1)",
                           records(holdout, key))
            split = db.total_changes - size
            if not size or not split:
                raise ValueError("need training data and distinct positions in the holdout games")
            size = db.total_changes
        else:
            if size < 2:
                raise ValueError("need at least two distinct positions")
            split = max(1, min(size - 1, round(size * fraction)))
        with train.open("xb") as training, validation.open("xb") as held_out:
            for i, (position, labels, reserved) in enumerate(db.execute(
                    "SELECT pos, labels, held_out FROM samples ORDER BY hash, pos")):
                validate = reserved if holdout else i < split
                (held_out if validate else training).write(position + labels)
        print(f"{size - split:,} training and {split:,} validation positions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--validation", type=Path)
    split = parser.add_mutually_exclusive_group()
    split.add_argument("--validation-fraction", type=float, default=0.1)
    split.add_argument("--holdout", type=Path, action="append", metavar="FILE",
                       help="use separately generated games for validation (repeatable)")
    split.add_argument("--exclude", type=Path, action="append", metavar="FILE",
                       help="write only training data, omitting fixed validation/test positions (repeatable)")
    parser.add_argument("--limit", type=int, help="use exactly the first N input records before deduplication")
    parser.add_argument("--cache-mib", type=int, default=64, help="SQLite page cache target in MiB")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if not 0 < args.validation_fraction < 1:
        parser.error("--validation-fraction must be between zero and one")
    try:
        prepare(args.inputs, args.train, args.validation, args.validation_fraction, args.seed,
                args.holdout, args.exclude, args.limit, args.cache_mib)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
