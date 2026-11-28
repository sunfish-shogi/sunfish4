// Label recorded positions with Sunfish4's legacy positional evaluator.
#include "core/record/CsaReader.hpp"
#include "core/util/CoreUtil.hpp"
#include "learn/training_data/TrainingData.hpp"
#include "search/eval/Evaluator.hpp"
#include <cstddef>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>

using namespace sunfish;

namespace {

bool usableMove(const Position& position, Move move) {
  if (!move.to().isStrictValid()) {
    return false;
  }
  if (move.isDrop()) {
    if (move.droppingPieceType().raw() >= PieceNumber::HandNum) {
      return false;
    }
  } else if (!move.from().isStrictValid() || move.from().dir(move.to()) == Direction::None) {
    return false;
  }
  return position.validateMove(move, position.getCheckState());
}

bool labelGame(const std::string& path, const Record& record, Evaluator& teacher, std::size_t game) {
  auto position = record.initialPosition;
  if (!position.getBlackKingSquare().isStrictValid() ||
      !position.getWhiteKingSquare().isStrictValid() || record.moveList.empty()) {
    std::cerr << path << ": missing king or empty game " << game << '\n';
    return false;
  }

  // Buffer one game so an invalid move never contributes a partial game.
  std::ostringstream rows;
  auto label = [&]() {
    rows << game << '\t' << position.toStringSFEN() << '\t'
         << teacher.calculatePositionalScore(position).raw() << '\n';
  };
  label();
  for (const auto move : record.moveList) {
    Piece captured;
    if (!usableMove(position, move) || !position.doMove(move, captured)) {
      std::cerr << path << ": invalid move in game " << game << '\n';
      return false;
    }
    label();
  }
  std::cout << rows.str();
  return !!std::cout;
}

bool labelFile(const std::string& path, Evaluator& teacher, std::size_t& game) {
  const auto extension = path.size() < 4 ? "" : path.substr(path.size() - 4);
  if (extension == ".csa") {
    std::ifstream file(path);
    Record record;
    if (!file || !CsaReader::read(file, record)) {
      std::cerr << path << ": could not read CSA game\n";
      return false;
    }
    return labelGame(path, record, teacher, game++);
  }
  if (extension == ".dat") {
    TrainingDataReader reader;
    if (!reader.open(path)) {
      std::cerr << path << ": could not open training data\n";
      return false;
    }
    const auto firstGame = game;
    Record record;
    while (reader.read(record)) {
      if (!labelGame(path, record, teacher, game++)) {
        return false;
      }
    }
    if (reader.failed() || game == firstGame) {
      std::cerr << path << ": truncated, unreadable or empty training data\n";
      return false;
    }
    return true;
  }
  std::cerr << path << ": expected a .csa or Sunfish4 training .dat file\n";
  return false;
}

} // namespace

int main(int argc, char** argv) {
  if (argc < 3) {
    std::cerr << "Usage: sunfish_nnue_data EVAL_BIN RECORD.csa|TRAINING.dat [...]\n";
    return 1;
  }

  CoreUtil::initialize();
  auto teacher = std::unique_ptr<Evaluator>(new Evaluator(Evaluator::InitType::Zero));
  if (!load(argv[1], *teacher)) {
    std::cerr << argv[1] << ": could not load legacy evaluation weights\n";
    return 1;
  }

  std::cout << "# Sunfish4 NNUE distillation v1\n";
  std::size_t game = 0;
  for (int i = 2; i < argc; ++i) {
    if (!labelFile(argv[i], *teacher, game)) {
      return 1;
    }
  }
  std::cout.flush();
  return std::cout ? 0 : 1;
}
