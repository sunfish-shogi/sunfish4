// Label recorded positions with Sunfish4's legacy positional evaluator.
#include "records.hpp"
#include "core/util/CoreUtil.hpp"
#include "search/eval/Evaluator.hpp"
#include <cstddef>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>

using namespace sunfish;

namespace {

bool labelGame(const std::string& path, const Record& record, Evaluator& teacher, std::size_t game) {
  auto position = record.initialPosition;
  if (!usableRecord(record)) {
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
  if (!readTrainingRecords(argv + 2, argv + argc,
      [&](const std::string& path, const Record& record, std::size_t game) {
        return labelGame(path, record, *teacher, game);
      })) {
    return 1;
  }
  std::cout.flush();
  return std::cout ? 0 : 1;
}
