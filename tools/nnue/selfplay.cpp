// Generate training positions using Sunfish4's material-only search.
#include "core/move/MoveGenerator.hpp"
#include "core/util/CoreUtil.hpp"
#include "search/Searcher.hpp"
#include "search/util/SearchUtil.hpp"
#include <algorithm>
#include <iostream>
#include <random>
#include <string>

using namespace sunfish;

namespace {

bool playRandomMove(Position& position, std::mt19937& random) {
  Moves moves;
  auto check = position.getCheckState();
  if (isCheck(check)) {
    MoveGenerator::generateEvasions(position, check, moves);
  } else {
    MoveGenerator::generateCaptures(position, moves);
    MoveGenerator::generateQuiets(position, moves);
  }
  std::shuffle(moves.begin(), moves.end(), random);
  for (auto move : moves) {
    Piece captured;
    if (position.doMove(move, captured)) {
      return true;
    }
  }
  return false;
}

} // namespace

int main(int argc, char** argv) {
  if (argc != 3) {
    std::cerr << "Usage: sunfish_nnue_data GAMES SEED\n";
    return 1;
  }

  const int games = std::stoi(argv[1]);
  std::mt19937 random(std::stoul(argv[2]));
  CoreUtil::initialize();
  SearchUtil::initialize();

  auto evaluator = std::make_shared<Evaluator>(Evaluator::InitType::Zero);
  Searcher searcher(evaluator);
  searcher.ttResizeMB(8);

  for (int game = 0; game < games; ++game) {
    searcher.clean();
    Position position(Position::Handicap::Even);
    const int openingPlies = std::uniform_int_distribution<int>(8, 20)(random);
    bool playable = true;
    for (int ply = 0; ply < openingPlies && playable; ++ply) {
      playable = playRandomMove(position, random);
    }
    for (int ply = 0; ply < 120 && playable; ++ply) {
      searcher.search(position, 2 * Searcher::Depth1Ply);
      const auto& result = searcher.getResult();
      if (result.move.isNone() || result.score >= Score::mate() ||
          result.score <= -Score::mate()) {
        break;
      }
      if (!position.inCheck()) {
        const int score = position.getTurn() == Turn::Black ? result.score.raw() : -result.score.raw();
        const int residual = score - evaluator->calculateMaterialScore(position).raw();
        std::cout << game << '\t' << position.toStringSFEN() << '\t' << residual << '\n';
      }
      Piece captured;
      playable = position.doMove(result.move, captured);
    }
  }

  return std::cout ? 0 : 1;
}
