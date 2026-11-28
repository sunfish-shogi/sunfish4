#!/usr/bin/env python3
"""Fit a small Sunfish4 NNUE to material-only self-play search scores."""

import argparse
from pathlib import Path
import re

import numpy as np


PIECES = {piece: index for index, piece in enumerate(
    ("P", "L", "N", "S", "G", "B", "R", "K", "+P", "+L", "+N", "+S", "", "+B", "+R")
)}
HIDDEN = 32
BOARD_FEATURES = 2 * 15 * 45
FEATURES = BOARD_FEATURES + 14
WEIGHT_SCALE = 32
SCORE_SCALE = 128


def encode(sfen):
    board, _, hand, _ = sfen.split()
    indices = [[], []]
    counts = []
    for rank, row in enumerate(board.split("/")):
        file = 0
        for token in re.findall(r"\+?[a-zA-Z]|[1-9]", row):
            if token.isdigit():
                file += int(token)
                continue
            piece = PIECES[token.upper()]
            owner = int(token.islower())
            for side in range(2):
                relative_rank = rank if side == 0 else 8 - rank
                base = ((owner != side) * 15 + piece) * 45
                indices[side].append(base + abs(file - 4) * 9 + relative_rank)
            counts.append(1)
            file += 1

    for count, token in re.findall(r"(\d*)([a-zA-Z])", hand):
        owner = int(token.islower())
        for side in range(2):
            indices[side].append(BOARD_FEATURES + (owner != side) * 7 + PIECES[token.upper()])
        counts.append(int(count or "1"))
    return indices, counts


def read_data(paths):
    samples = []
    for file_index, path in enumerate(paths):
        with path.open() as data:
            for line in data:
                game, sfen, score = line.rstrip("\n").split("\t")
                features, counts = encode(sfen)
                samples.append((features, counts, float(score), (int(game) + file_index) % 10 == 0))
    width = max(len(row[1]) for row in samples)
    ids = np.full((len(samples), 2, width), FEATURES, dtype=np.int32)
    counts = np.zeros((len(samples), width, 1), dtype=np.float32)
    labels = np.zeros(len(samples), dtype=np.float32)
    validation = np.zeros(len(samples), dtype=bool)
    for index, (features, multiplicities, score, held_out) in enumerate(samples):
        size = len(multiplicities)
        ids[index, :, :size] = features
        counts[index, :size, 0] = multiplicities
        labels[index] = np.clip(score, -384, 384) / SCORE_SCALE
        validation[index] = held_out
    return ids, counts, labels, validation


def quantize(weights):
    return np.rint(weights * WEIGHT_SCALE).clip(-128, 127).astype(np.int8)


def train(paths, output, epochs):
    ids, counts, labels, validation = read_data(paths)
    training = np.flatnonzero(~validation)
    held_out = np.flatnonzero(validation)
    if not training.size or not held_out.size:
        raise ValueError("Training and validation each need at least one game")

    random = np.random.default_rng(4)
    embeddings = random.normal(0, 0.05, (FEATURES + 1, HIDDEN)).astype(np.float32)
    embeddings[-1] = 0
    bias = np.full(HIDDEN, 0.5, dtype=np.float32)
    head = random.normal(0, 0.05, HIDDEN).astype(np.float32)
    params = [embeddings, bias, head]
    first_moments = [np.zeros_like(param) for param in params]
    second_moments = [np.zeros_like(param) for param in params]
    step = 0

    expected = labels[held_out] * SCORE_SCALE
    baseline = np.sqrt(np.mean(expected**2))
    best_rmse = float("inf")
    for epoch in range(epochs):
        order = random.permutation(training)
        for start in range(0, len(order), 256):
            batch = order[start:start + 256]
            features = ids[batch]
            weights = counts[batch, None]
            if epoch >= epochs // 2:
                active_embeddings, active_bias, active_head = [
                    quantize(param).astype(np.float32) / WEIGHT_SCALE for param in params
                ]
            else:
                active_embeddings, active_bias, active_head = params
            accumulator = (active_embeddings[features] * weights).sum(axis=2) + active_bias
            hidden = accumulator.clip(0, 127 / WEIGHT_SCALE)
            difference = hidden[:, 0] - hidden[:, 1]
            error = (difference @ active_head - labels[batch]) / len(batch)
            gradient = error[:, None, None] * active_head * np.array([1, -1], dtype=np.float32)[None, :, None]
            gradient *= (accumulator > 0) & (accumulator < 127 / WEIGHT_SCALE)
            embedding_gradient = np.zeros_like(embeddings)
            np.add.at(embedding_gradient, features, gradient[:, :, None] * weights)
            step += 1
            gradients = [embedding_gradient, gradient.sum(axis=(0, 1)), difference.T @ error]
            for param, grad, first, second in zip(params, gradients, first_moments, second_moments):
                grad = grad + 0.003 * param
                first *= 0.9
                first += 0.1 * grad
                second *= 0.999
                second += 0.001 * grad * grad
                param -= 0.002 * (first / (1 - 0.9**step)) / (
                    np.sqrt(second / (1 - 0.999**step)) + 1e-8
                )


        input_weights, bias_weights, output_weights = map(quantize, params)
        hidden = ((input_weights[ids[held_out]].astype(np.int32) * counts[held_out, None])
                  .sum(axis=2) + bias_weights).clip(0, 127)
        predictions = np.trunc((hidden[:, 0] - hidden[:, 1]) @ output_weights / 8)
        rmse = np.sqrt(np.mean((predictions - expected)**2))
        if rmse < best_rmse:
            best_rmse = rmse
            best_epoch = epoch + 1
            best_weights = input_weights, bias_weights, output_weights

    input_weights, bias_weights, output_weights = best_weights
    print(f"{len(training)} training and {len(held_out)} validation positions")
    print(f"Validation RMSE at epoch {best_epoch}: {best_rmse:.1f} (material-only baseline: {baseline:.1f})")
    output.write_bytes(b"SF4NNUE1" + bias_weights.tobytes() + input_weights[:-1].tobytes()
                       + output_weights.tobytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, default=Path("nnue.bin"))
    parser.add_argument("--epochs", type=int, default=20)
    args = parser.parse_args()
    if args.epochs < 1:
        parser.error("--epochs must be positive")
    train(args.data, args.output, args.epochs)
