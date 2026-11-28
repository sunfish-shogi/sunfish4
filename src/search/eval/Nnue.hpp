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
    HiddenSize = 32,
    SquareFeatures = 45,
    BoardFeatures = 2 * PieceNumber::TypeNum * SquareFeatures,
    FeatureCount = BoardFeatures + 2 * PieceNumber::HandNum,
  };

  // Each side sees its own pieces as friendly and its home rank as rank 9.
  using Layer = std::array<int32_t, HiddenSize>;
  using Accumulator = std::array<Layer, 2>;

  static std::unique_ptr<Nnue> load(std::istream& stream);

  Accumulator refresh(const Position& position) const;
  void update(Accumulator& accumulator, const Position& position,
              Move move, Piece captured) const;
  int evaluate(const Accumulator& accumulator) const;

private:
  friend class Evaluator;
  Nnue() = default;

  using Weights = std::array<int8_t, HiddenSize>;

  void addBoard(Accumulator& accumulator, Piece piece, Square square, int delta) const;
  void addHand(Accumulator& accumulator, bool black, PieceType type, int delta) const;
  void addFeature(Layer& layer, int feature, int delta) const;
  int evaluate(const Layer& layer) const;

  std::array<Weights, FeatureCount> input_;
  Weights bias_;
  Weights output_;
};

} // namespace sunfish

#endif // SUNFISH_SEARCH_EVAL_NNUE_HPP__
