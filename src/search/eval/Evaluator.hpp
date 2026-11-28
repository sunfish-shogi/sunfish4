/* Evaluator.hpp
 *
 * Kubo Ryosuke
 */

#ifndef SUNFISH_SEARCH_EVAL_EVALUATOR_HPP__
#define SUNFISH_SEARCH_EVAL_EVALUATOR_HPP__

#include "common/Def.hpp"
#include "core/base/Piece.hpp"
#include "core/move/Move.hpp"
#include "core/position/Position.hpp"
#include "search/eval/EvalCache.hpp"
#include "search/eval/Score.hpp"
#if SUNFISH_USE_NNUE
#include "search/eval/Nnue.hpp"
#else
#include "search/eval/FeatureVector.hpp"
#endif
#include <memory>
#include <cstdint>

namespace sunfish {

#if !SUNFISH_USE_NNUE
inline int32_t positionalScoreScale() {
  return 32;
}
#endif

class Evaluator {
public:

#if !SUNFISH_USE_NNUE
  using FVType = FeatureVector<int16_t>;
  using OFVType = OptimizedFeatureVector<int16_t>;
#endif

  enum class InitType {
    Default,
    Zero,
  };

  enum class DataSourceType {
    EvalBin,
    Zero,
    Custom,
    Nnue,
  };

  static std::shared_ptr<Evaluator> sharedEvaluator();

  static const char* weightsFileName();

  Evaluator(InitType type);

  void initializeZero();

  void onChanged(DataSourceType dataSourceType);

  Score calculateMaterialScore(const Position& position) const;

  Score calculateMaterialScoreDiff(Score score,
                                   const Position& position,
                                   Move move,
                                   Piece captured) const;

  Score calculatePositionalScore(const Position& position);

#if SUNFISH_USE_NNUE
  Score calculateTotalScore(Score materialScore,
                            const Position& position,
                            const Nnue::Accumulator* accumulator = nullptr);

  const Nnue& nnue() const {
    return nnue_;
  }

  bool loadNnue(std::istream& stream);
#else
  Score calculateTotalScore(Score materialScore, const Position& position);
#endif

  Score estimateScore(Score score,
                      const Position& position,
                      Move move);

#if !SUNFISH_USE_NNUE && !MATERIAL_LEARNING_ONLY
  OFVType& ofv() {
    return ofv_;
  }
#endif

  DataSourceType dataSourceType() const {
    return dataSourceType_;
  }

private:

  EvalCache cache_;

#if SUNFISH_USE_NNUE
  Nnue nnue_;
#elif !MATERIAL_LEARNING_ONLY
  OFVType ofv_;
#endif

  DataSourceType dataSourceType_;

};

#if !SUNFISH_USE_NNUE
bool load(const char* path, Evaluator::FVType& fv);

bool load(Evaluator::FVType& fv);

bool load(const char* path, Evaluator::OFVType& ofv);

bool load(Evaluator::OFVType& ofv);

bool load(const char* path, Evaluator& eval);

bool load(Evaluator& eval);

bool save(const char* path, const Evaluator::FVType& fv);

bool save(const Evaluator::FVType& fv);

bool save(const char* path, const Evaluator::OFVType& ofv);

bool save(const Evaluator::OFVType& ofv);
#endif

inline std::ostream& operator<<(std::ostream& os, const Evaluator::DataSourceType dataSourceType) {
  switch (dataSourceType) {
  case Evaluator::DataSourceType::EvalBin:
    os << "EvalBin";
    break;
  case Evaluator::DataSourceType::Zero:
    os << "Zero";
    break;
  case Evaluator::DataSourceType::Custom:
    os << "Custom";
    break;
  case Evaluator::DataSourceType::Nnue:
    os << "NNUE";
    break;
  default:
    os << static_cast<int>(dataSourceType);
    break;
  }
  return os;
}

} // namespace sunfish

#endif // SUNFISH_SEARCH_EVAL_EVALUATOR_HPP__
