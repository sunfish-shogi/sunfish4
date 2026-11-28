#ifndef SUNFISH_TOOLS_NNUE_RECORDS_HPP__
#define SUNFISH_TOOLS_NNUE_RECORDS_HPP__

#include "core/record/Record.hpp"
#include <cstddef>
#include <functional>
#include <string>

namespace sunfish {

using RecordVisitor = std::function<bool(const std::string&, const Record&, std::size_t)>;

bool usableMove(const Position& position, Move move);
bool usableRecord(const Record& record);
bool readTrainingRecords(char** begin, char** end, const RecordVisitor& visit);

} // namespace sunfish

#endif
