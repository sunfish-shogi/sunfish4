#include "search/eval/Nnue.hpp"
#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <istream>

namespace sunfish {

std::unique_ptr<Nnue> Nnue::load(std::istream& stream) {
  const char magic[] = "SF4NNUE1";
  char header[sizeof(magic) - 1];
  if (!stream.read(header, sizeof(header)) ||
      std::memcmp(header, magic, sizeof(header)) != 0) {
    return nullptr;
  }

  std::unique_ptr<Nnue> network(new Nnue);
  const auto readWeights = [&stream](Weights& weights) {
    return !!stream.read(reinterpret_cast<char*>(weights.data()), weights.size());
  };
  if (!readWeights(network->bias_)) {
    return nullptr;
  }
  for (auto& weights : network->input_) {
    if (!readWeights(weights)) {
      return nullptr;
    }
  }
  if (!readWeights(network->output_) || stream.peek() != std::char_traits<char>::eof() ||
      stream.bad()) {
    return nullptr;
  }
  return network;
}

Nnue::Accumulator Nnue::refresh(const Position& position) const {
  Accumulator accumulator;
  for (auto& layer : accumulator) {
    std::copy(bias_.begin(), bias_.end(), layer.begin());
  }

  auto occupied = position.getBOccupiedBitboard() | position.getWOccupiedBitboard();
  BB_EACH(square, occupied) {
    addBoard(accumulator, position.getPieceOnBoard(square), square, 1);
  }
  for (int i = 0; i < PieceNumber::HandNum; ++i) {
    PieceType type(i);
    addHand(accumulator, true, type, position.getBlackHandPieceCount(type));
    addHand(accumulator, false, type, position.getWhiteHandPieceCount(type));
  }
  return accumulator;
}

void Nnue::update(Accumulator& accumulator, const Position& position,
                  Move move, Piece captured) const {
  // The position already reflects the legal move and the next side to move.
  auto piece = position.getPieceOnBoard(move.to());
  if (move.isDrop()) {
    addHand(accumulator, piece.isBlack(), move.droppingPieceType(), -1);
  } else {
    auto before = move.isPromotion() ? piece.unpromote() : piece;
    addBoard(accumulator, before, move.from(), -1);
    if (!captured.isEmpty()) {
      addBoard(accumulator, captured, move.to(), -1);
      addHand(accumulator, piece.isBlack(), captured.hand(), 1);
    }
  }
  addBoard(accumulator, piece, move.to(), 1);
}

void Nnue::addBoard(Accumulator& accumulator, Piece piece, Square square, int delta) const {
  // Mirror files about the center so left/right reflection preserves the score.
  const int file = std::abs(square.getFile() - 5);
  const int rank = square.getRank() - 1;
  const int friendly = piece.type().raw() * SquareFeatures + file * 9;
  const int enemy = friendly + PieceNumber::TypeNum * SquareFeatures;
  if (piece.isBlack()) {
    addFeature(accumulator[0], friendly + rank, delta);
    addFeature(accumulator[1], enemy + 8 - rank, delta);
  } else {
    addFeature(accumulator[0], enemy + rank, delta);
    addFeature(accumulator[1], friendly + 8 - rank, delta);
  }
}

void Nnue::addHand(Accumulator& accumulator, bool black, PieceType type, int delta) const {
  const int friendly = BoardFeatures + type.raw();
  const int enemy = friendly + PieceNumber::HandNum;
  addFeature(accumulator[black ? 0 : 1], friendly, delta);
  addFeature(accumulator[black ? 1 : 0], enemy, delta);
}

void Nnue::addFeature(Layer& layer, int feature, int delta) const {
  const auto& weights = input_[feature];
  for (int i = 0; i < HiddenSize; ++i) {
    layer[i] += weights[i] * delta;
  }
}

int Nnue::evaluate(const Layer& layer) const {
  int score = 0;
  for (int i = 0; i < HiddenSize; ++i) {
    score += std::max(0, std::min(127, layer[i])) * output_[i];
  }
  return score;
}

int Nnue::evaluate(const Accumulator& accumulator) const {
  return (evaluate(accumulator[0]) - evaluate(accumulator[1])) / 8;
}

} // namespace sunfish
