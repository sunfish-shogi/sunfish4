#pragma once

#include "core/position/Position.hpp"
#include <array>
#include <cstdint>

namespace sunfish {

// PackedSfenValue stores score and outcome from the side to move.
struct Psv {
  std::array<uint8_t, 40> bytes{};

  static unsigned encodeMove(Move move);
  bool pack(const Position& position, int score, Move move, unsigned ply);
  bool unpack(Position& position) const;
  int score() const;
  unsigned move() const;
  unsigned ply() const;
  int result() const;
  void setResult(int outcome);
};

bool parseStart(const std::string& sfen, Position& position, unsigned& ply);

} // namespace sunfish
