#!/usr/bin/env python3
"""Learn NNUE move preferences from recorded games."""

import argparse
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from network import MODELS, SCORE_SCALE, WEIGHT_SCALE, Adam, forward, gradients
from network import initial_parameters, quantize, weight_bytes

DATA_HEADER = "# Sunfish4 NNUE move learning v1"
BATCH_SIZE = 256
SEARCH_WINDOW = 256
GAIN = 7 / SEARCH_WINDOW
# Same static score limit as Evaluator::calculateTotalScore.
SCORE_LIMIT = 15000 - 256


def load_parameters(path, model):
    data = path.read_bytes()
    header_size = len(model.magic)
    if not data.startswith(model.magic) or len(data) != header_size + (model.features + 2) * model.hidden:
        raise ValueError(f"{path}: invalid weights for this model")
    weights = np.frombuffer(data, dtype=np.int8, offset=header_size).astype(np.float32) / WEIGHT_SCALE
    bias, head = weights[:model.hidden], weights[-model.hidden:]
    embeddings = weights[model.hidden:-model.hidden].reshape(model.features, model.hidden)
    return [np.pad(embeddings, ((0, 1), (0, 0))), bias, head]


def batches(path, model, validation, random=None):
    pairs = []
    fail_high = 0
    with path.open(encoding="utf-8") as data:
        if data.readline().rstrip("\n") != DATA_HEADER:
            raise ValueError(f"{path}: invalid move learning data header")
        for line_number, line in enumerate(data, start=2):
            game, turn, failed, *leaves = line.rstrip("\n").split("\t")
            if validation is not None and (int(game) % 10 == 0) != validation:
                continue
            side = int(turn)
            failed = int(failed)
            if side not in (-1, 1) or failed < 0 or len(leaves) < 2 or len(leaves) % 2:
                raise ValueError(f"{path}:{line_number}: invalid move learning example")
            fail_high += failed
            if len(leaves) >= 4:
                recorded = (model.encode(leaves[0]), int(leaves[1]))
                for index in range(2, len(leaves), 2):
                    alternative = (model.encode(leaves[index]), int(leaves[index + 1]))
                    pairs.append((recorded, alternative, side))
            if len(pairs) >= BATCH_SIZE * 4:
                yield from minibatches(pairs, fail_high, random)
                pairs, fail_high = [], 0
    yield from minibatches(pairs, fail_high, random)


def minibatches(pairs, fail_high, random):
    if random is not None:
        random.shuffle(pairs)
    for start in range(0, len(pairs), BATCH_SIZE):
        yield pairs[start:start + BATCH_SIZE], fail_high
        fail_high = 0
    if fail_high:
        yield [], fail_high


def evaluate_batch(pairs, model, active):
    leaves = [leaf for recorded, alternative, _ in pairs for leaf in (recorded, alternative)]
    width = max(len(encoded[1]) for encoded, _ in leaves)
    indices = np.full((len(leaves), 2, width), model.features, dtype=np.int32)
    counts = np.zeros((len(leaves), 1, width, 1), dtype=np.float32)
    material = np.empty(len(leaves), dtype=np.float32)
    for i, ((features, multiplicities), score) in enumerate(leaves):
        size = len(multiplicities)
        indices[i, :, :size] = features
        counts[i, 0, :size, 0] = multiplicities
        material[i] = score

    embeddings, bias, head = active
    accumulator, difference = forward(indices, counts, embeddings, bias)
    raw_scores = np.trunc((difference @ head) * SCORE_SCALE) + material
    total = raw_scores.clip(-SCORE_LIMIT, SCORE_LIMIT).reshape(-1, 2)
    side = np.asarray([pair[2] for pair in pairs], dtype=np.float32)
    margin = side * (total[:, 1] - total[:, 0])
    # Legacy loss is sigmoid(alternative - recorded), with hard endpoints.
    loss = 1 / (1 + np.exp(-GAIN * margin.clip(-SEARCH_WINDOW, SEARCH_WINDOW)))
    loss[margin <= -SEARCH_WINDOW] = 0
    loss[margin >= SEARCH_WINDOW] = 1
    slope = (loss - loss * loss) * (GAIN * SCORE_SCALE / len(pairs)) * side
    error = np.column_stack((-slope, slope)).ravel()
    error *= np.abs(raw_scores) < SCORE_LIMIT
    return indices, counts, accumulator, difference, error, loss, margin


def active_parameters(params):
    # Search, training forward pass and validation all use quantized weights.
    return [quantize(param).astype(np.float32) / WEIGHT_SCALE for param in params]


def validate(path, model, params):
    comparable = failures = correct = 0
    loss = 0.0
    active = active_parameters(params)
    for pairs, fail_high in batches(path, model, validation=True):
        failures += fail_high
        if pairs:
            *_, losses, margins = evaluate_batch(pairs, model, active)
            comparable += len(pairs)
            loss += losses.sum(dtype=np.float64)
            correct += np.count_nonzero(margins <= 0)
    if not comparable:
        return None
    return (loss + failures) / (comparable + failures), correct / comparable, comparable, failures


def train_epoch(dataset, model, params, optimizer, random, split):
    learned = 0
    for pairs, _ in batches(dataset, model, validation=split, random=random):
        if not pairs:
            continue
        active = active_parameters(params)
        ids, counts, accumulator, difference, error, *_ = evaluate_batch(pairs, model, active)
        optimizer.update(gradients(ids, counts, accumulator, difference, active[2],
                                   error, params[0].shape))
        learned += len(pairs)
    return learned


def learn(args):
    model = MODELS[args.model]
    random = np.random.default_rng(4)
    params = load_parameters(args.init, model) if args.init else initial_parameters(model, random)
    # Fine-tuning an opening prefix should not decay unused input rows.
    optimizer = Adam(params)
    data_tool = args.data_tool.resolve()

    with tempfile.TemporaryDirectory(prefix="nnue-learning-", dir=args.output.parent) as directory:
        weights = Path(directory) / model.filename
        dataset = Path(directory) / "pairs.tsv"
        for iteration in range(1, args.rounds + 1):
            weights.write_bytes(weight_bytes(model, list(map(quantize, params))))
            print(f"Round {iteration}/{args.rounds}: searching game moves and alternatives", flush=True)
            with dataset.open("wb") as output:
                subprocess.run(
                    [data_tool, weights, str(args.depth), str(args.max_plies), *args.records],
                    stdout=output, check=True,
                )

            before = validate(dataset, model, params)
            split = False
            for epoch in range(1, args.epochs + 1):
                learned = train_epoch(dataset, model, params, optimizer, random, split)
                if not learned and split is False:
                    # Small inputs can have comparable pairs in the holdout game only.
                    split, before = None, None
                    learned = train_epoch(dataset, model, params, optimizer, random, split)
                if not learned:
                    raise ValueError("No comparable training pairs from the recorded positions.")
                print(f"  Epoch {epoch}: {learned:,} training pairs", flush=True)

            if before is None:
                print("  Validation requires a separate game with comparable pairs.", flush=True)
            else:
                after, agreement, comparable, failures = validate(dataset, model, params)
                print(f"  Validation on the same lines: loss {before[0]:.4f} -> {after:.4f}, "
                      f"recorded move at least as good on {agreement:.1%} of {comparable:,} pairs "
                      f"({failures:,} additional fail-highs)", flush=True)

        weights.write_bytes(weight_bytes(model, list(map(quantize, params))))
        weights.replace(args.output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path, nargs="+", help="Sunfish4 training .dat or .csa game files")
    parser.add_argument("--data-tool", type=Path, required=True, help="path to sunfish_nnue_learn_data")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", choices=MODELS, default="MIRRORED_HALF_KP",
                        help="NNUE architecture (default: %(default)s)")
    parser.add_argument("--init", type=Path, help="initial NNUE weights for the same model")
    parser.add_argument("--rounds", type=int, default=3, help="number of searches with updated weights")
    parser.add_argument("--epochs", type=int, default=1, help="training passes over the lines from each search")
    parser.add_argument("--depth", type=int, default=1, help="legacy learning depth after each root move")
    parser.add_argument("--max-plies", type=int, default=0, help="limit each game to this prefix (0 uses all moves)")
    args = parser.parse_args()
    if args.rounds < 1 or args.epochs < 1 or args.depth < 1 or args.max_plies < 0:
        parser.error("rounds, epochs and depth must be positive, and max-plies must be nonnegative")
    try:
        learn(args)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
