#!/usr/bin/env python3
"""Distill Sunfish4 legacy positional scores into an NNUE model."""

import argparse
from collections import namedtuple
from pathlib import Path
import re

import numpy as np


PIECES = {piece: index for index, piece in enumerate(
    ("P", "L", "N", "S", "G", "B", "R", "K", "+P", "+L", "+N", "+S", "", "+B", "+R")
)}
BOARD_TYPES = {piece: index for index, piece in enumerate(
    piece for piece in PIECES if piece
)}
RELATIVE_TYPES = {piece: index for index, piece in enumerate(
    piece for piece in BOARD_TYPES if piece != "K"
)}
HAND_OFFSETS = (0, 18, 22, 26, 30, 34, 36, 38)
V1_BOARD_FEATURES = 2 * len(PIECES) * 45
BOARD_FEATURES = 2 * len(BOARD_TYPES) * 81
RELATIVE_FEATURES = 2 * len(RELATIVE_TYPES) * 17 * 17
KING_RELATIVE_FEATURES = BOARD_FEATURES + RELATIVE_FEATURES + 2 * HAND_OFFSETS[-1]
WEIGHT_SCALE = 32
SCORE_SCALE = 128
DATA_HEADER = "# Sunfish4 NNUE distillation v1"


def parse_sfen(sfen):
    board, _, hand, _ = sfen.split()
    pieces = []
    for rank, row in enumerate(board.split("/")):
        file = 0
        for token in re.findall(r"\+?[a-zA-Z]|[1-9]", row):
            if token.isdigit():
                file += int(token)
                continue
            pieces.append((token.upper(), int(token.islower()), file, rank))
            file += 1
    hands = [(PIECES[token.upper()], int(token.islower()), int(count or "1"))
             for count, token in re.findall(r"(\d*)([a-zA-Z])", hand)]
    return pieces, hands


def encode_v1(sfen):
    pieces, hands = parse_sfen(sfen)
    indices = [[], []]
    counts = [1] * len(pieces)
    for piece, owner, file, rank in pieces:
        for side in range(2):
            relative_rank = rank if side == 0 else 8 - rank
            base = ((owner != side) * len(PIECES) + PIECES[piece]) * 45
            indices[side].append(base + abs(file - 4) * 9 + relative_rank)
    for piece, owner, count in hands:
        for side in range(2):
            indices[side].append(V1_BOARD_FEATURES + (owner != side) * 7 + piece)
        counts.append(count)
    return indices, counts


def encode_king_relative(sfen):
    pieces, hands = parse_sfen(sfen)
    kings = {owner: (file, rank) for piece, owner, file, rank in pieces if piece == "K"}
    indices = [[], []]
    for side in range(2):
        king_file, king_rank = kings[side]
        for piece, owner, file, rank in pieces:
            enemy = owner != side
            square = file * 9 + rank
            if side == 1:
                square = 80 - square
            base = (enemy * len(BOARD_TYPES) + BOARD_TYPES[piece]) * 81
            indices[side].append(base + square)
            if piece != "K":
                direction = 1 if side == 0 else -1
                dx = direction * (file - king_file) + 8
                dy = direction * (rank - king_rank) + 8
                relative_type = enemy * len(RELATIVE_TYPES) + RELATIVE_TYPES[piece]
                indices[side].append(BOARD_FEATURES + (relative_type * 17 + dx) * 17 + dy)
        for piece, owner, count in hands:
            base = BOARD_FEATURES + RELATIVE_FEATURES + (owner != side) * HAND_OFFSETS[-1]
            indices[side].extend(base + HAND_OFFSETS[piece] + i for i in range(count))
    return indices, [1] * len(indices[0])


Model = namedtuple("Model", "hidden features magic filename encode")
MODELS = {
    "V1": Model(32, V1_BOARD_FEATURES + 14, b"SF4NNUE1", "nnue.bin", encode_v1),
    "KING_RELATIVE": Model(64, KING_RELATIVE_FEATURES, b"SF4NNUE2",
                           "nnue-king-relative.bin", encode_king_relative),
    "KING_RELATIVE_128": Model(128, KING_RELATIVE_FEATURES, b"SF4NNUE3",
                               "nnue-king-relative-128.bin", encode_king_relative),
}


def read_data(paths, model):
    samples = []
    for file_index, path in enumerate(paths):
        with path.open(encoding="utf-8") as data:
            if data.readline().rstrip("\n") != DATA_HEADER:
                raise ValueError(f"{path}: expected a dataset from sunfish_nnue_data")
            for line_number, line in enumerate(data, start=2):
                try:
                    game, sfen, score = line.rstrip("\n").split("\t")
                    game, score = int(game), int(score)
                    if game < 0 or not -32768 <= score <= 32767:
                        raise ValueError("Game ID or score out of range")
                    features, counts = model.encode(sfen)
                    samples.append((features, counts, score, (game + file_index) % 10 == 0))
                except (KeyError, ValueError) as error:
                    raise ValueError(f"{path}:{line_number}: invalid distillation row") from error
    if not samples:
        raise ValueError("No positions in the distillation dataset")
    width = max(len(row[1]) for row in samples)
    ids = np.full((len(samples), 2, width), model.features, dtype=np.int32)
    counts = np.zeros((len(samples), width, 1), dtype=np.float32)
    labels = np.zeros(len(samples), dtype=np.float32)
    validation = np.zeros(len(samples), dtype=bool)
    for index, (features, multiplicities, score, held_out) in enumerate(samples):
        size = len(multiplicities)
        ids[index, :, :size] = features
        counts[index, :size, 0] = multiplicities
        labels[index] = score / SCORE_SCALE
        validation[index] = held_out
    return ids, counts, labels, validation


def quantize(weights):
    return np.rint(weights * WEIGHT_SCALE).clip(-128, 127).astype(np.int8)


def initial_parameters(model, random):
    embeddings = random.normal(0, 0.05, (model.features + 1, model.hidden)).astype(np.float32)
    embeddings[-1] = 0
    bias = np.full(model.hidden, 0.5, dtype=np.float32)
    head = random.normal(0, 0.05, model.hidden).astype(np.float32)
    return [embeddings, bias, head]


def weight_bytes(model, weights):
    embeddings, bias, head = weights
    return model.magic + bias.tobytes() + embeddings[:-1].tobytes() + head.tobytes()


def forward(features, weights, embeddings, bias):
    accumulator = (embeddings[features] * weights).sum(axis=2) + bias
    hidden = accumulator.clip(0, 127 / WEIGHT_SCALE)
    return accumulator, hidden[:, 0] - hidden[:, 1]


def gradients(features, weights, accumulator, difference, head, error, embedding_shape):
    gradient = error[:, None, None] * head * np.array([1, -1], dtype=np.float32)[None, :, None]
    gradient *= (accumulator > 0) & (accumulator < 127 / WEIGHT_SCALE)
    embedding_gradient = np.zeros(embedding_shape, dtype=np.float32)
    np.add.at(embedding_gradient, features, gradient[:, :, None] * weights)
    return [embedding_gradient, gradient.sum(axis=(0, 1)), difference.T @ error]


class Adam:
    def __init__(self, params, l2=0.003):
        self.params = params
        self.l2 = l2
        self.first_moments = [np.zeros_like(param) for param in params]
        self.second_moments = [np.zeros_like(param) for param in params]
        self.step = 0

    def update(self, parameter_gradients):
        self.step += 1
        for param, grad, first, second in zip(self.params, parameter_gradients,
                                               self.first_moments, self.second_moments):
            grad = grad + self.l2 * param
            first *= 0.9
            first += 0.1 * grad
            second *= 0.999
            second += 0.001 * grad * grad
            param -= 0.002 * (first / (1 - 0.9**self.step)) / (
                np.sqrt(second / (1 - 0.999**self.step)) + 1e-8
            )


def train(paths, output, epochs, model):
    ids, counts, labels, validation = read_data(paths, model)
    training = np.flatnonzero(~validation)
    held_out = np.flatnonzero(validation)
    if not training.size or not held_out.size:
        raise ValueError("Training and validation each need at least one game")

    random = np.random.default_rng(4)
    params = initial_parameters(model, random)
    optimizer = Adam(params)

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
            accumulator, difference = forward(features, weights, active_embeddings, active_bias)
            error = (difference @ active_head - labels[batch]) / len(batch)
            optimizer.update(gradients(features, weights, accumulator, difference, active_head,
                                       error, params[0].shape))

        input_weights, bias_weights, output_weights = map(quantize, params)
        squared_error = 0
        for start in range(0, len(held_out), 256):
            batch = held_out[start:start + 256]
            hidden = ((input_weights[ids[batch]].astype(np.int32) * counts[batch, None])
                      .sum(axis=2) + bias_weights).clip(0, 127)
            predictions = np.trunc((hidden[:, 0] - hidden[:, 1]) @ output_weights / 8)
            squared_error += np.square(predictions - labels[batch] * SCORE_SCALE).sum()
        rmse = np.sqrt(squared_error / len(held_out))
        if rmse < best_rmse:
            best_rmse = rmse
            best_epoch = epoch + 1
            best_weights = input_weights, bias_weights, output_weights

    input_weights, bias_weights, output_weights = best_weights
    print(f"{len(training)} training and {len(held_out)} validation positions")
    print(f"Validation RMSE at epoch {best_epoch}: {best_rmse:.1f} (material-only baseline: {baseline:.1f})")
    output.write_bytes(weight_bytes(model, (input_weights, bias_weights, output_weights)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, nargs="+")
    parser.add_argument("--model", choices=MODELS, default="KING_RELATIVE")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--epochs", type=int, default=20)
    args = parser.parse_args()
    if args.epochs < 1:
        parser.error("--epochs must be positive")
    model = MODELS[args.model]
    try:
        train(args.data, args.output or Path(model.filename), args.epochs, model)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
