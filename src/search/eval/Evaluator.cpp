/* Evaluator.cpp
 *
 * Kubo Ryosuke
 */

#include "search/eval/Evaluator.hpp"
#if !SUNFISH_USE_NNUE
#include "search/eval/FeatureTemplates.hpp"
#endif
#include "search/eval/Material.hpp"
#include "logger/Logger.hpp"
#include <algorithm>
#include <fstream>
#include <mutex>
#include <memory>
#include <cstring>

namespace {

using sunfish::Score;

CONSTEXPR_CONST Score EnteringKing = 1000;
#if SUNFISH_USE_NNUE
constexpr int NnueScoreLimit = Score::Mate - 256;

int scalePositionalScore(int score) {
#if defined(SUNFISH_NNUE_POSITION_PERCENT) && SUNFISH_NNUE_POSITION_PERCENT != 100
  return static_cast<int>(static_cast<int64_t>(score) * SUNFISH_NNUE_POSITION_PERCENT / 100);
#else
  return score;
#endif
}

Score boundedNnueScore(int score) {
  return static_cast<Score::RawType>(std::max(-NnueScoreLimit, std::min(NnueScoreLimit, score)));
}
#else
const char* const EvalBin = "eval.bin"; // optimized
const char* const EvalExBin = "eval-ex.bin"; // expanded
#endif

} // namespace

namespace sunfish {

std::shared_ptr<Evaluator> Evaluator::sharedEvaluator() {
  static std::weak_ptr<Evaluator> wptr;
  static std::mutex mutex;

  std::lock_guard<std::mutex> lock(mutex);
  std::shared_ptr<Evaluator> sptr = wptr.lock();
  if (!sptr) {
    sptr = std::make_shared<Evaluator>(InitType::Default);
    wptr = sptr;
  }

  return sptr;
}

const char* Evaluator::weightsFileName() {
#if SUNFISH_USE_NNUE
  return SUNFISH_NNUE_WEIGHTS_FILE;
#else
  return EvalBin;
#endif
}

Evaluator::Evaluator(InitType type) {
  if (type == InitType::Default) {
#if SUNFISH_USE_NNUE
    std::ifstream file(weightsFileName(), std::ios::binary);
    if (loadNnue(file)) {
      return;
    }
    LOG(warning) << "failed to load: " << weightsFileName();
#else
    if (load(*this)) {
      return;
    }
#endif
  }
  initializeZero();
}

#if SUNFISH_USE_NNUE
bool Evaluator::loadNnue(std::istream& stream) {
  auto network = Nnue::load(stream);
  if (!network) {
    return false;
  }
  nnue_ = *network;
  onChanged(DataSourceType::Nnue);
  return true;
}
#endif

void Evaluator::initializeZero() {
#if SUNFISH_USE_NNUE
  nnue_.clear();
#elif !MATERIAL_LEARNING_ONLY
  memset(reinterpret_cast<void*>(&ofv_), 0, sizeof(ofv_));
#endif
  onChanged(DataSourceType::Zero);
}

void Evaluator::onChanged(DataSourceType dataSourceType) {
  cache_.clear();
  dataSourceType_ = dataSourceType;
}

Score Evaluator::calculateMaterialScore(const Position& position) const {
  Score score = Score::zero();

  auto& blackHand = position.getBlackHand();
  score += material::pawn()   * blackHand.get(PieceType::pawn  ());
  score += material::lance()  * blackHand.get(PieceType::lance ());
  score += material::knight() * blackHand.get(PieceType::knight());
  score += material::silver() * blackHand.get(PieceType::silver());
  score += material::gold()   * blackHand.get(PieceType::gold  ());
  score += material::bishop() * blackHand.get(PieceType::bishop());
  score += material::rook()   * blackHand.get(PieceType::rook  ());

  auto& whiteHand = position.getWhiteHand();
  score -= material::pawn()   * whiteHand.get(PieceType::pawn  ());
  score -= material::lance()  * whiteHand.get(PieceType::lance ());
  score -= material::knight() * whiteHand.get(PieceType::knight());
  score -= material::silver() * whiteHand.get(PieceType::silver());
  score -= material::gold()   * whiteHand.get(PieceType::gold  ());
  score -= material::bishop() * whiteHand.get(PieceType::bishop());
  score -= material::rook()   * whiteHand.get(PieceType::rook  ());

  Bitboard occ = position.getBOccupiedBitboard() | position.getWOccupiedBitboard();
  occ.unset(position.getBlackKingSquare());
  occ.unset(position.getWhiteKingSquare());

  BB_EACH(square, occ) {
    auto piece = position.getPieceOnBoard(square);

    if (piece.isBlack()) {
      score += material::score(piece);
    } else {
      score -= material::score(piece);
    }
  }

  if (position.getBlackKingSquare().getRank() <= 3) {
    score += EnteringKing;
  }

  if (position.getWhiteKingSquare().getRank() >= 7) {
    score -= EnteringKing;
  }

  return score;
}

Score Evaluator::calculateMaterialScoreDiff(Score score,
                                            const Position& position,
                                            Move move,
                                            Piece captured) const {
  Piece piece = position.getPieceOnBoard(move.to());
  if (move.isPromotion()) {
    if (position.getTurn() == Turn::White) {
      score += material::promotionScore(piece);
    } else {
      score -= material::promotionScore(piece);
    }
  } else if (piece == Piece::blackKing()) {
    if (move.from().getRank() >= 4 && move.to().getRank() <= 3) {
      score += EnteringKing;
    } else if (move.from().getRank() <= 3 && move.to().getRank() >= 4) {
      score -= EnteringKing;
    }
  } else if (piece == Piece::whiteKing()) {
    if (move.from().getRank() <= 6 && move.to().getRank() >= 7) {
      score -= EnteringKing;
    } else if (move.from().getRank() >= 7 && move.to().getRank() <= 6) {
      score += EnteringKing;
    }
  }

  if (!captured.isEmpty()) {
    if (position.getTurn() == Turn::White) {
      score += material::exchangeScore(captured);
    } else {
      score -= material::exchangeScore(captured);
    }
  }

  return score;
}

Score Evaluator::calculatePositionalScore(const Position& position) {
#if SUNFISH_USE_NNUE
  return boundedNnueScore(scalePositionalScore(nnue_.evaluate(nnue_.refresh(position))));
#elif !MATERIAL_LEARNING_ONLY
  int32_t score = operate<FeatureOperationType::Evaluate>
                         (ofv_, position, 0);
  return static_cast<Score::RawType>(score / positionalScoreScale());
#else
  return 0;
#endif
}

#if SUNFISH_USE_NNUE
Score Evaluator::calculateTotalScore(Score materialScore,
                                     const Position& position,
                                     const Nnue::Accumulator* accumulator) {
#else
Score Evaluator::calculateTotalScore(Score materialScore, const Position& position) {
#endif
  Score score;
  if (cache_.check(position.getHash(), score)) {
    return score;
  }

#if SUNFISH_USE_NNUE
  const int positionalScore = accumulator ? nnue_.evaluate(*accumulator)
                                          : nnue_.evaluate(nnue_.refresh(position));
  // Keep static scores outside the range reserved for mate distances.
  score = boundedNnueScore(materialScore.raw() + scalePositionalScore(positionalScore));
#else
  score = materialScore + calculatePositionalScore(position);
#endif

  cache_.entry(position.getHash(), score);

  return score;
}

Score Evaluator::estimateScore(Score score,
                               const Position& position,
                               Move move) {
  if (move.isPromotion()) {
    Piece piece = position.getPieceOnBoard(move.from());
    if (position.getTurn() == Turn::Black) {
      score += material::promotionScore(piece);
    } else {
      score -= material::promotionScore(piece);
    }
  }

  Piece captured = position.getPieceOnBoard(move.to());
  if (!captured.isEmpty()) {
    if (position.getTurn() == Turn::Black) {
      score += material::exchangeScore(captured);
    } else {
      score -= material::exchangeScore(captured);
    }
  }

  return score;
}

#if !SUNFISH_USE_NNUE
bool load(const char* path, Evaluator::FVType& fv) {
  std::ifstream file(path, std::ios::in | std::ios::binary);
  if (!file) {
    LOG(warning) << "failed to open: " << path;
    return false;
  }

  char ver[32] = { 0 };
  uint8_t len;
  if (!file.read(reinterpret_cast<char*>(&len), sizeof(len)) || len >= sizeof(ver)) {
    LOG(warning) << "invalid feature vector version";
    file.close();
    return false;
  }
  file.read(reinterpret_cast<char*>(ver), len);
  if (strcmp(SUNFISH_FV_VERSION, ver) != 0) {
    LOG(warning) << "invalid feature vector version: " << ver;
    file.close();
    return false;
  }

  file.read(reinterpret_cast<char*>(&fv), sizeof(Evaluator::FVType));

  if (!file) {
    LOG(warning) << "failed to read a file: " << path;
    file.close();
    return false;
  }

  file.close();

  return true;
}

bool load(Evaluator::FVType& fv) {
  return load(EvalExBin, fv);
}

bool load(const char* path, Evaluator::OFVType& ofv) {
  std::ifstream file(path, std::ios::in | std::ios::binary);
  if (!file) {
    LOG(warning) << "failed to open: " << path;
    return false;
  }

  char ver[32] = { 0 };
  uint8_t len;
  if (!file.read(reinterpret_cast<char*>(&len), sizeof(len)) || len >= sizeof(ver)) {
    LOG(warning) << "invalid feature vector version";
    file.close();
    return false;
  }
  file.read(reinterpret_cast<char*>(ver), len);
  if (strcmp(SUNFISH_FV_VERSION, ver) != 0) {
    LOG(warning) << "invalid feature vector version: " << ver;
    file.close();
    return false;
  }

  memset(reinterpret_cast<void*>(&ofv), 0, sizeof(Evaluator::OFVType));

  file.read(reinterpret_cast<char*>(&ofv), sizeof(Evaluator::OFVType));

  if (!file) {
    LOG(warning) << "failed to read a file: " << path;
    file.close();
    return false;
  }

  file.close();

  return true;
}

bool load(Evaluator::OFVType& ofv) {
  return load(EvalBin, ofv);
}

bool load(const char* path, Evaluator& eval) {
#if !MATERIAL_LEARNING_ONLY
  if (!load(path, eval.ofv())) {
    return false;
  }
#endif // !MATERIAL_LEARNING_ONLY
  eval.onChanged(Evaluator::DataSourceType::EvalBin);
  return true;
}

bool load(Evaluator& eval) {
  return load(EvalBin, eval);
}

bool save(const char* path, const Evaluator::FVType& fv) {
  std::ofstream file(path, std::ios::out | std::ios::binary);
  if (!file) {
    LOG(warning) << "failed to open: " << path;
    return false;
  }

  const char* ver = SUNFISH_FV_VERSION;
  uint8_t len = strlen(ver);
  file.write(reinterpret_cast<const char*>(&len), sizeof(len));
  file.write(reinterpret_cast<const char*>(ver), len);

  file.write(reinterpret_cast<const char*>(&fv), sizeof(Evaluator::FVType));

  file.close();

  return true;
}

bool save(const Evaluator::FVType& fv) {
  return save(EvalExBin, fv);
}

bool save(const char* path, const Evaluator::OFVType& ofv) {
  std::ofstream file(path, std::ios::out | std::ios::binary);
  if (!file) {
    LOG(warning) << "failed to open: " << path;
    return false;
  }

  const char* ver = SUNFISH_FV_VERSION;
  uint8_t len = strlen(ver);
  file.write(reinterpret_cast<const char*>(&len), sizeof(len));
  file.write(reinterpret_cast<const char*>(ver), len);

  file.write(reinterpret_cast<const char*>(&ofv), sizeof(Evaluator::OFVType));

  if (!file) {
    LOG(warning) << "failed to write a file: " << path;
    file.close();
    return false;
  }

  file.close();

  return true;
}

bool save(const Evaluator::OFVType& ofv) {
  return save(EvalBin, ofv);
}
#endif // !SUNFISH_USE_NNUE

} // namespace sunfish
