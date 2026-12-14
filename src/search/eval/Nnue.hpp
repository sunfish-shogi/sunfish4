#ifndef SUNFISH_SEARCH_EVAL_NNUE_HPP__
#define SUNFISH_SEARCH_EVAL_NNUE_HPP__

#include "core/position/Position.hpp"
#include <array>
#include <cstdint>
#include <iosfwd>
#include <memory>

namespace sunfish {

class Nnue {
public:
  enum {
    HiddenSize = SUNFISH_NNUE_HIDDEN_SIZE,
#if SUNFISH_NNUE_MIRRORED_HALF_KP
    HandCounts = 38,
    BoardPieceTypes = 9,
    KingSquares = 45,
    PieceFeatures = 2 * HandCounts + 2 * BoardPieceTypes * Square::N,
    FeatureCount = KingSquares * PieceFeatures,
#elif SUNFISH_NNUE_KING_RELATIVE
    BoardPieceTypes = 14,
    RelativePieceTypes = BoardPieceTypes - 1,
    RelativeDimension = 17,
    HandCounts = 38,
    BoardFeatures = 2 * BoardPieceTypes * Square::N,
    RelativeFeatures = 2 * RelativePieceTypes * RelativeDimension * RelativeDimension,
    FeatureCount = BoardFeatures + RelativeFeatures + 2 * HandCounts,
#else
    SquareFeatures = 45,
    BoardFeatures = 2 * PieceNumber::TypeNum * SquareFeatures,
    FeatureCount = BoardFeatures + 2 * PieceNumber::HandNum,
#endif
  };

  // Each side sees its own pieces as friendly and its home rank as rank 9.
  using Layer = std::array<int32_t, HiddenSize>;
  using Accumulator = std::array<Layer, 2>;

#if SUNFISH_NNUE_MIRRORED_HALF_KP
  // The king is oriented to the perspective. Board squares use the original position.
  static int boardFeature(bool black, Square king, Piece piece, Square square);
  static int handFeature(bool friendly, Square king, PieceType type, int count);
#endif
  static const char* weightMagic();
  static std::unique_ptr<Nnue> load(std::istream& stream);

  Accumulator refresh(const Position& position) const;
  void update(Accumulator& accumulator, const Position& position,
              Move move, Piece captured) const;
  int evaluate(const Accumulator& accumulator) const;

private:
  friend class Evaluator;
  Nnue() = default;

  using Weights = std::array<int8_t, HiddenSize>;

  void clear();

#if SUNFISH_NNUE_KING_RELATIVE || SUNFISH_NNUE_MIRRORED_HALF_KP
  Layer refreshLayer(const Position& position, bool black) const;
  void addBoard(Layer& layer, bool black, Square king, Piece piece, Square square, int delta) const;
  void addHand(Layer& layer, bool friendly, Square king, PieceType type, int count, int delta) const;
#else
  void addBoard(Accumulator& accumulator, Piece piece, Square square, int delta) const;
  void addHand(Accumulator& accumulator, bool black, PieceType type, int delta) const;
#endif
  void addFeature(Layer& layer, int feature, int delta) const;
  int evaluate(const Layer& layer) const;

  std::array<Weights, FeatureCount> input_;
  Weights bias_;
  Weights output_;
};

} // namespace sunfish

#endif // SUNFISH_SEARCH_EVAL_NNUE_HPP__
