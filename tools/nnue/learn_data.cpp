// Search the recorded move and alternatives and export their PV leaves.
#include "records.hpp"
#include "core/util/CoreUtil.hpp"
#include "learn/training_data/MoveLearning.hpp"
#include "search/Searcher.hpp"
#include "search/util/SearchUtil.hpp"
#include <climits>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>

using namespace sunfish;

namespace {

bool parseInteger(const char* text, int lower, int upper, int& value) {
  char* end;
  const auto number = std::strtol(text, &end, 10);
  if (text == end || *end != '\0' || number < lower || number > upper) {
    return false;
  }
  value = static_cast<int>(number);
  return true;
}

bool writeLeaf(std::ostream& rows, Position position, const LearningLine& line, Evaluator& evaluator) {
  Piece captured;
  if (!position.doMove(line.move, captured)) {
    return false;
  }
  for (unsigned ply = 0; ply < line.pv.size(); ++ply) {
    if (!position.doMove(line.pv.getMove(ply), captured)) {
      return false;
    }
  }
  rows << '\t' << position.toStringSFEN() << '\t' << evaluator.calculateMaterialScore(position).raw();
  return true;
}

bool writeGame(const std::string& path, const Record& record, std::size_t game,
               Searcher& searcher, int depth, int maxPlies) {
  if (!usableRecord(record)) {
    std::cerr << path << ": missing king or empty game " << game << '\n';
    return false;
  }

  searcher.clean();
  auto position = record.initialPosition;
  auto& evaluator = *searcher.getEvaluator();
  std::vector<LearningLine> lines;
  std::ostringstream rows;
  for (std::size_t ply = 0; ply < record.moveList.size(); ++ply) {
    if (maxPlies && ply >= static_cast<std::size_t>(maxPlies)) {
      break;
    }
    const auto played = record.moveList[ply];
    int failHigh;
    if (!usableMove(position, played) ||
        !findLearningLines(position, played, searcher, depth, lines, failHigh)) {
      std::cerr << path << ": illegal move in game " << game << ", ply " << ply << '\n';
      return false;
    }

    if (lines.size() > 1 || (!lines.empty() && failHigh > 0)) {
      rows << game << '\t' << (position.getTurn() == Turn::Black ? 1 : -1) << '\t' << failHigh;
      for (const auto& line : lines) {
        if (!writeLeaf(rows, position, line, evaluator)) {
          std::cerr << path << ": illegal principal variation in game " << game
                    << ", ply " << ply << '\n';
          return false;
        }
      }
      rows << '\n';
    }

    Piece captured;
    if (!position.doMove(played, captured)) {
      return false;
    }
  }
  std::cout << rows.str();
  return !!std::cout;
}

} // namespace

int main(int argc, char** argv) {
  int depth, maxPlies;
  if (argc < 5 || !parseInteger(argv[2], 1, PV::MaxSize - 2, depth) ||
      !parseInteger(argv[3], 0, INT_MAX, maxPlies)) {
    std::cerr << "Usage: sunfish_nnue_learn_data WEIGHTS DEPTH MAX_PLIES RECORD.csa|TRAINING.dat [...]\n";
    return 1;
  }
  depth = depth * Searcher::Depth1Ply + Searcher::Depth1Ply / 2;

  CoreUtil::initialize();
  SearchUtil::initialize();
  auto evaluator = std::make_shared<Evaluator>(Evaluator::InitType::Zero);
  std::ifstream weights(argv[1], std::ios::binary);
  if (!evaluator->loadNnue(weights)) {
    std::cerr << argv[1] << ": could not load weights for this NNUE build\n";
    return 1;
  }

  Searcher searcher(evaluator);
  auto config = searcher.getConfig();
  config.optimumTimeMs = SearchConfig::InfinityTime;
  config.maximumTimeMs = SearchConfig::InfinityTime;
  searcher.setConfig(config);
  searcher.ttResizeMB(8);
  std::cout << "# Sunfish4 NNUE move learning v1\n";
  if (!readTrainingRecords(argv + 4, argv + argc,
      [&](const std::string& path, const Record& record, std::size_t game) {
        return writeGame(path, record, game, searcher, depth, maxPlies);
      })) {
    return 1;
  }
  std::cout.flush();
  return std::cout ? 0 : 1;
}
