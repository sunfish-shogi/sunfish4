#include "records.hpp"
#include "core/record/CsaReader.hpp"
#include "learn/training_data/TrainingData.hpp"
#include <fstream>
#include <iostream>

namespace sunfish {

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

bool usableRecord(const Record& record) {
  return !record.moveList.empty() && record.initialPosition.getBlackKingSquare().isStrictValid()
         && record.initialPosition.getWhiteKingSquare().isStrictValid();
}

namespace {

bool readFile(const std::string& path, const RecordVisitor& visit, std::size_t& game) {
  const auto extension = path.size() < 4 ? "" : path.substr(path.size() - 4);
  if (extension == ".csa") {
    std::ifstream file(path);
    Record record;
    if (!file || !CsaReader::read(file, record)) {
      std::cerr << path << ": could not read CSA game\n";
      return false;
    }
    return visit(path, record, game++);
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
      if (!visit(path, record, game++)) {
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

bool readTrainingRecords(char** begin, char** end, const RecordVisitor& visit) {
  std::size_t game = 0;
  for (auto it = begin; it != end; ++it) {
    if (!readFile(*it, visit, game)) {
      return false;
    }
  }
  return true;
}

} // namespace sunfish
