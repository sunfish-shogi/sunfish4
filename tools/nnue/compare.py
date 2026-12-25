#!/usr/bin/env python3
"""Evaluate exported HalfKP weights on a shared PSV test set, writing CSV to stdout."""

import argparse
import csv
import math
from pathlib import Path
import sys

from network import load_parameters
from train import HALF_KP_MODELS, HalfKP, validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", dest="validation", type=Path, required=True)
    parser.add_argument("--data-tool", default="out/build/nnue-half-kp/sunfish_psv")
    parser.add_argument("--validation-mix", type=float, default=0.75)
    parser.add_argument("--temperature", type=float, default=600)
    parser.add_argument("--batch-size", type=int, default=8192)
    parser.add_argument("weights", type=Path, nargs="+")
    args = parser.parse_args()
    if not 0 <= args.validation_mix <= 1 or args.batch_size < 1:
        parser.error("validation mix must be in [0, 1] and batch size must be positive")
    if not math.isfinite(args.temperature) or args.temperature <= 0:
        parser.error("temperature must be positive and finite")
    try:
        size = args.validation.stat().st_size
        if not size or size % 40:
            parser.error("expected non-empty 40-byte PSV records")
        writer = None
        for path in args.weights:
            with path.open("rb") as stream:
                magic = stream.read(8)
            model = next((m for m in HALF_KP_MODELS.values() if m.magic == magic), None)
            if model is None:
                raise ValueError(f"{path}: unsupported mirrored HalfKP format")
            net = HalfKP(load_parameters(path, model), model)
            for metrics in validate(net, args, "cpu", verbose=False):
                # An exported network has no original floating-point weights.
                metrics.pop("quantization_rmse")
                row = dict(weights=str(path), validation_mix=args.validation_mix,
                           temperature=args.temperature, **metrics)
                if writer is None:
                    writer = csv.DictWriter(sys.stdout, fieldnames=row.keys())
                    writer.writeheader()
                writer.writerow(row)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
