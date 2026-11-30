#ifndef SUNFISH_LEARN_TRAINING_DATA_MOVE_LEARNING_HPP__
#define SUNFISH_LEARN_TRAINING_DATA_MOVE_LEARNING_HPP__

#include "search/tree/PV.hpp"
#include <vector>

namespace sunfish {

class Position;
class Searcher;

CONSTEXPR_CONST int LearningSearchWindow = 256;

struct LearningLine {
  Move move;
  PV pv;
};

// The first line is the recorded move. A mating recorded line produces no
// examples. The position is restored before returning.
bool findLearningLines(Position& position, Move played, Searcher& searcher, int depth,
                      std::vector<LearningLine>& lines, int& failHigh);

} // namespace sunfish

#endif
