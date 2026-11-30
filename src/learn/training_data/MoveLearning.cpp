#include "learn/training_data/MoveLearning.hpp"
#include "core/move/MoveGenerator.hpp"
#include "search/Searcher.hpp"

namespace sunfish {

bool findLearningLines(Position& position, Move played, Searcher& searcher, int depth,
                      std::vector<LearningLine>& lines, int& failHigh) {
  lines.clear();
  failHigh = 0;

  Piece captured;
  if (!position.doMove(played, captured)) {
    return false;
  }
  searcher.search(position, depth, -Score::mate(), Score::mate());
  position.undoMove(played, captured);

  const auto& playedResult = searcher.getResult();
  if (playedResult.score >= Score::mate() || playedResult.score <= -Score::mate()) {
    return true;
  }

  const auto alpha = -playedResult.score - LearningSearchWindow;
  const auto beta = -playedResult.score + LearningSearchWindow;
  lines.push_back({played, playedResult.pv});

  Moves moves;
  const auto check = position.getCheckState();
  if (isCheck(check)) {
    MoveGenerator::generateEvasions(position, check, moves);
  } else {
    MoveGenerator::generateCaptures(position, moves);
    MoveGenerator::generateQuiets(position, moves);
  }

  for (auto move : moves) {
    if (move == played || !position.doMove(move, captured)) {
      continue;
    }
    searcher.search(position, depth, -beta, -alpha);
    position.undoMove(move, captured);
    const auto& result = searcher.getResult();
    const auto score = -result.score;
    if (score >= beta) {
      ++failHigh;
    } else if (score > alpha) {
      lines.push_back({move, result.pv});
    }
  }
  return true;
}

} // namespace sunfish
