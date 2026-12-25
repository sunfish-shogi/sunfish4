#!/usr/bin/env python3
"""NNUE feature layouts and training operations."""

from collections import namedtuple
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
MIRRORED_BOARD_FEATURES = 2 * len(PIECES) * 45
BOARD_FEATURES = 2 * len(BOARD_TYPES) * 81
RELATIVE_FEATURES = 2 * len(RELATIVE_TYPES) * 17 * 17
KING_RELATIVE_FEATURES = BOARD_FEATURES + RELATIVE_FEATURES + 2 * HAND_OFFSETS[-1]
HALF_KP_TYPES = {piece: index for index, piece in enumerate(("P", "L", "N", "S", "G", "B", "R", "+B", "+R"))}
HALF_KP_PIECE_FEATURES = 2 * HAND_OFFSETS[-1] + 2 * len(HALF_KP_TYPES) * 81
WEIGHT_SCALE = 32
SCORE_SCALE = 128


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


def encode_mirrored_piece_square(sfen):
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
            indices[side].append(MIRRORED_BOARD_FEATURES + (owner != side) * 7 + piece)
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


def encode_mirrored_half_kp(sfen):
    pieces, hands = parse_sfen(sfen)
    kings = {owner: (file, rank) for piece, owner, file, rank in pieces if piece == "K"}
    indices = [[], []]
    for side in range(2):
        king_file, king_rank = kings[side]
        if side == 1:
            king_file, king_rank = 8 - king_file, 8 - king_rank
        mirror = king_file > 4
        if mirror:
            king_file = 8 - king_file
        king_base = (king_file * 9 + king_rank) * HALF_KP_PIECE_FEATURES

        for piece, owner, file, rank in pieces:
            if piece == "K":
                continue
            if side == 1:
                file, rank = 8 - file, 8 - rank
            if mirror:
                file = 8 - file
            piece_type = HALF_KP_TYPES.get(piece, HALF_KP_TYPES["G"])
            owner_type = (owner != side) * len(HALF_KP_TYPES) + piece_type
            indices[side].append(king_base + 2 * HAND_OFFSETS[-1]
                                 + owner_type * 81 + file * 9 + rank)
        for piece, owner, count in hands:
            base = king_base + (owner != side) * HAND_OFFSETS[-1] + HAND_OFFSETS[piece]
            indices[side].extend(base + i for i in range(count))
    return indices, [1] * len(indices[0])


Model = namedtuple("Model", "hidden features magic filename encode")
MODELS = {
    "MIRRORED_PIECE_SQUARE": Model(32, MIRRORED_BOARD_FEATURES + 14, b"SF4NNUE1",
                                   "nnue-mirrored-piece-square.bin", encode_mirrored_piece_square),
    "KING_RELATIVE": Model(64, KING_RELATIVE_FEATURES, b"SF4NNUE2",
                           "nnue-king-relative.bin", encode_king_relative),
    "KING_RELATIVE_128": Model(128, KING_RELATIVE_FEATURES, b"SF4NNUE3",
                               "nnue-king-relative-128.bin", encode_king_relative),
    "MIRRORED_HALF_KP": Model(32, 45 * HALF_KP_PIECE_FEATURES, b"SF4NNUE4",
                              "nnue-mirrored-half-kp.bin", encode_mirrored_half_kp),
    "MIRRORED_HALF_KP_64": Model(64, 45 * HALF_KP_PIECE_FEATURES, b"SF4NNUE5",
                                 "nnue-mirrored-half-kp-64.bin", encode_mirrored_half_kp),
    "MIRRORED_HALF_KP_128": Model(128, 45 * HALF_KP_PIECE_FEATURES, b"SF4NNUE6",
                                  "nnue-mirrored-half-kp-128.bin", encode_mirrored_half_kp),
}


def quantize(weights):
    return np.rint(weights * WEIGHT_SCALE).clip(-128, 127).astype(np.int8)


def initial_parameters(model, random):
    embeddings = random.normal(0, 0.05, (model.features + 1, model.hidden)).astype(np.float32)
    embeddings[-1] = 0
    bias = np.full(model.hidden, 0.5, dtype=np.float32)
    head = random.normal(0, 0.05, model.hidden).astype(np.float32)
    return [embeddings, bias, head]


def load_parameters(path, model):
    data = path.read_bytes()
    header_size = len(model.magic)
    if not data.startswith(model.magic) or len(data) != header_size + (model.features + 2) * model.hidden:
        raise ValueError(f"{path}: invalid weights for this model")
    weights = np.frombuffer(data, dtype=np.int8, offset=header_size).astype(np.float32) / WEIGHT_SCALE
    bias, head = weights[:model.hidden], weights[-model.hidden:]
    embeddings = weights[model.hidden:-model.hidden].reshape(model.features, model.hidden)
    return [np.pad(embeddings, ((0, 1), (0, 0))), bias, head]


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
    def __init__(self, params):
        self.params = params
        self.first_moments = [np.zeros_like(param) for param in params]
        self.second_moments = [np.zeros_like(param) for param in params]
        self.step = 0

    def update(self, parameter_gradients):
        self.step += 1
        for param, grad, first, second in zip(self.params, parameter_gradients,
                                               self.first_moments, self.second_moments):
            first *= 0.9
            first += 0.1 * grad
            second *= 0.999
            second += 0.001 * grad * grad
            param -= 0.002 * (first / (1 - 0.9**self.step)) / (
                np.sqrt(second / (1 - 0.999**self.step)) + 1e-8
            )
