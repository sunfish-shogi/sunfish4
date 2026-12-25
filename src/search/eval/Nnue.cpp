#include "search/eval/Nnue.hpp"
#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <istream>

namespace sunfish {

const char* Nnue::weightMagic() {
#if SUNFISH_NNUE_MIRRORED_HALF_KP
#if SUNFISH_NNUE_HIDDEN_SIZE == 128
  return "SF4NNUE6";
#elif SUNFISH_NNUE_HIDDEN_SIZE == 64
  return "SF4NNUE5";
#else
  static_assert(HiddenSize == 32, "Unsupported mirrored HalfKP width");
  return "SF4NNUE4";
#endif
#elif SUNFISH_NNUE_HIDDEN_SIZE == 128
  return "SF4NNUE3";
#elif SUNFISH_NNUE_KING_RELATIVE
  return "SF4NNUE2";
#else
  return "SF4NNUE1";
#endif
}

std::unique_ptr<Nnue> Nnue::load(std::istream& stream) {
  char header[8];
  if (!stream.read(header, sizeof(header)) ||
      std::memcmp(header, weightMagic(), sizeof(header)) != 0) {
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

void Nnue::clear() {
  bias_.fill(0);
  output_.fill(0);
  for (auto& row : input_) {
    row.fill(0);
  }
}

#if SUNFISH_NNUE_KING_RELATIVE || SUNFISH_NNUE_MIRRORED_HALF_KP

namespace {

// Rows for pawn, lance, knight, silver, gold, bishop and rook, respectively.
constexpr int HandOffsets[] = {0, 18, 22, 26, 30, 34, 36, Nnue::HandCounts};

Square orientedKingSquare(const Position& position, bool black) {
  const auto king = black ? position.getBlackKingSquare() : position.getWhiteKingSquare();
  return black || !king.isValid() ? king : king.psym();
}

#if SUNFISH_NNUE_MIRRORED_HALF_KP
// Normalize the king to files 5–9, which occupy square indices 0–44.
bool mirrorForKing(Square king) {
  return king.getFile() < 5;
}

int kingFeatureBase(Square king) {
  const auto normalized = mirrorForKing(king) ? king.hsym() : king;
  return normalized.raw() * Nnue::PieceFeatures;
}
#endif

} // namespace

#if SUNFISH_NNUE_MIRRORED_HALF_KP
int Nnue::boardFeature(bool black, Square king, Piece piece, Square square) {
  const int rawType = piece.type().raw();
  const bool enemy = piece.isBlack() != black;
  const auto oriented = black ? square : square.psym();
  // HalfKP groups promoted minor pieces with Gold and distinguishes Horse and Dragon.
  int type = rawType;
  if (rawType >= PieceNumber::Horse) {
    type = rawType - PieceNumber::Horse + 7;
  } else if (rawType > PieceNumber::King) {
    type = PieceNumber::Gold;
  }
  const auto normalized = mirrorForKing(king) ? oriented.hsym() : oriented;
  const int board = (enemy * BoardPieceTypes + type) * Square::N + normalized.raw();
  return kingFeatureBase(king) + 2 * HandCounts + board;
}

int Nnue::handFeature(bool friendly, Square king, PieceType type, int count) {
  return kingFeatureBase(king) + (friendly ? 0 : HandCounts) + HandOffsets[type.raw()] + count - 1;
}
#endif

Nnue::Accumulator Nnue::refresh(const Position& position) const {
  return {{refreshLayer(position, true), refreshLayer(position, false)}};
}

Nnue::Layer Nnue::refreshLayer(const Position& position, bool black) const {
  Layer layer;
  std::copy(bias_.begin(), bias_.end(), layer.begin());

  const auto king = orientedKingSquare(position, black);
  auto occupied = position.getBOccupiedBitboard() | position.getWOccupiedBitboard();
  BB_EACH(square, occupied) {
    addBoard(layer, black, king, position.getPieceOnBoard(square), square, 1);
  }
  for (int i = 0; i < PieceNumber::HandNum; ++i) {
    const PieceType type(i);
    for (int count = 1; count <= position.getBlackHandPieceCount(type); ++count) {
      addHand(layer, black, king, type, count, 1);
    }
    for (int count = 1; count <= position.getWhiteHandPieceCount(type); ++count) {
      addHand(layer, !black, king, type, count, 1);
    }
  }
  return layer;
}

void Nnue::update(Accumulator& accumulator, const Position& position,
                  Move move, Piece captured) const {
  // The caller has already applied the legal move.
  const auto piece = position.getPieceOnBoard(move.to());
  const bool blackMoved = piece.isBlack();
  const auto& hand = blackMoved ? position.getBlackHand() : position.getWhiteHand();

  for (int side = 0; side < 2; ++side) {
    const bool black = side == 0;
    const bool friendly = black == blackMoved;
    auto& layer = accumulator[side];
    if (friendly && piece.type() == PieceType::king()) {
      // Only the moving king's own view has a new anchor.
      layer = refreshLayer(position, black);
      continue;
    }

    const auto king = orientedKingSquare(position, black);
    if (move.isDrop()) {
      const auto type = move.droppingPieceType();
      addHand(layer, friendly, king, type, hand.get(type) + 1, -1);
    } else {
      const auto before = move.isPromotion() ? piece.unpromote() : piece;
      addBoard(layer, black, king, before, move.from(), -1);
      if (!captured.isEmpty()) {
        addBoard(layer, black, king, captured, move.to(), -1);
        const auto type = captured.hand();
        addHand(layer, friendly, king, type, hand.get(type), 1);
      }
    }
    addBoard(layer, black, king, piece, move.to(), 1);
  }
}

void Nnue::addBoard(Layer& layer, bool black, Square king, Piece piece,
                    Square square, int delta) const {
#if SUNFISH_NNUE_MIRRORED_HALF_KP
  if (piece.type() != PieceType::king() && king.isValid()) {
    addFeature(layer, boardFeature(black, king, piece, square), delta);
  }
#else
  const int rawType = piece.type().raw();
  const bool enemy = piece.isBlack() != black;
  const auto oriented = black ? square : square.psym();
  const int type = rawType - (rawType >= PieceNumber::Horse); // Skip the unused type slot.
  const int board = (enemy * BoardPieceTypes + type) * Square::N + oriented.raw();
  addFeature(layer, board, delta);

  if (rawType == PieceNumber::King || !king.isValid()) {
    return;
  }
  const int dx = king.getFile() - oriented.getFile() + 8;
  const int dy = oriented.getRank() - king.getRank() + 8;
  const int relativeType = type - (rawType > PieceNumber::King);
  const int relative = ((enemy * RelativePieceTypes + relativeType) * RelativeDimension + dx)
                       * RelativeDimension + dy;
  addFeature(layer, BoardFeatures + relative, delta);
#endif
}

void Nnue::addHand(Layer& layer, bool friendly, Square king, PieceType type,
                   int count, int delta) const {
  const int row = HandOffsets[type.raw()] + count - 1;
  if (count <= 0 || row >= HandOffsets[type.raw() + 1]) {
    return;
  }
#if SUNFISH_NNUE_MIRRORED_HALF_KP
  if (!king.isValid()) {
    return;
  }
  addFeature(layer, handFeature(friendly, king, type, count), delta);
#else
  (void)king;
  const int base = BoardFeatures + RelativeFeatures;
  addFeature(layer, base + (friendly ? 0 : HandCounts) + row, delta);
#endif
}

#else // Mirrored piece-square features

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

#endif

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
