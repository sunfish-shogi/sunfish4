// Convert PSV records or stream the engine's own HalfKP inputs to train.py.
#include "psv.hpp"
#include "core/record/SfenParser.hpp"
#include "core/util/CoreUtil.hpp"
#include "search/eval/Evaluator.hpp"
#include <fstream>
#include <iostream>
#include <sstream>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

using namespace sunfish;

namespace {

bool pack(std::string line, Psv& row) {
  const auto split = line.find('\t');
  unsigned ply;
  Position position;
  if (!parseStart(line.substr(0, split), position, ply)) return false;
  int score = 0, result = 0;
  Move move = Move::none();
  if (split != std::string::npos) {
    std::istringstream meta(line.substr(split + 1));
    std::string token, extra;
    if (!(meta >> score >> token >> result) || (meta >> extra) || result < -1 || result > 1 ||
        !SfenParser::parseMove(token, move)) return false;
    if (!move.isNone()) {
      if (!move.to().isStrictValid() || (move.isDrop() && move.droppingPieceType().raw() >= PieceNumber::HandNum) ||
          move.toStringSFEN() != token) return false;
      const bool black = position.getTurn() == Turn::Black;
      const int rank = black ? move.to().getRank() : 10 - move.to().getRank();
      if (!move.isDrop()) {
        if (!move.from().isStrictValid() || move.from().dir(move.to()) == Direction::None) return false;
        const int fromRank = black ? move.from().getRank() : 10 - move.from().getRank();
        if (move.isPromotion() && rank > 3 && fromRank > 3) return false;
      }
      const auto type = move.isDrop() ? move.droppingPieceType() : position.getPieceOnBoard(move.from()).type();
      if (!move.isPromotion() && ((rank == 1 && (type == PieceType::pawn() || type == PieceType::lance())) ||
                                  (rank <= 2 && type == PieceType::knight()))) return false;
      Piece captured;
      if (!position.validateMove(move, position.getCheckState()) || !position.doMove(move, captured)) return false;
      if (move.isDrop() && type == PieceType::pawn() && position.isMate()) return false;
      position.undoMove(move, captured);
    }
  }
  if (!row.pack(position, score, move, ply)) return false;
  row.setResult(result);
  return true;
}

bool printRow(const Position& position, const Psv& row) {
  std::string sfen = position.toStringSFEN();
  sfen.erase(sfen.rfind(' ') + 1);
  std::string move = "none";
  if (row.move()) {
    const unsigned from = (row.move() >> 7) & 127;
    const unsigned to = row.move() & 127;
    if (to >= 81) return false;
    const Square dest = Square(to).hsym();
    if (row.move() & 0x4000) {
      constexpr int types[] = {0, 0, 1, 2, 3, 5, 6, 4};
      if (from < 1 || from > 7 || (row.move() & 0x8000)) return false;
      move = Move(PieceType(types[from]), dest).toStringSFEN();
    } else {
      if (from >= 81) return false;
      move = Move(Square(from).hsym(), dest, row.move() & 0x8000).toStringSFEN();
    }
  }
  std::cout << sfen << row.ply() << '\t' << row.score() << '\t' << move << '\t' << row.result() << '\n';
  return true;
}

void features(const Position& position, const Psv& row, const Evaluator& evaluator) {
  // Native int32 stream, consumed locally by NumPy. All labels use Black's perspective.
  std::array<int32_t, 80> values;
  auto out = values.begin();
  for (bool black : {true, false}) {
    const auto king = black ? position.getBlackKingSquare() : position.getWhiteKingSquare().psym();
    SQUARE_EACH(square) {
      const auto pc = position.getPieceOnBoard(square);
      if (!pc.isEmpty() && pc.type() != PieceType::king()) {
        *out++ = Nnue::boardFeature(black, king, pc, square);
      }
    }
    for (bool owner : {true, false}) {
      const auto& hand = owner ? position.getBlackHand() : position.getWhiteHand();
      for (int i = 0; i < PieceNumber::HandNum; ++i) {
        const PieceType type(i);
        for (int n = 1; n <= hand.get(type); ++n) {
          *out++ = Nnue::handFeature(owner == black, king, type, n);
        }
      }
    }
  }
  const int sign = position.getTurn() == Turn::Black ? 1 : -1;
  *out++ = evaluator.calculateMaterialScore(position).raw();
  *out++ = sign * row.score();
  *out++ = sign * row.result();
  *out++ = row.ply();
  std::cout.write(reinterpret_cast<const char*>(values.data()), sizeof(values));
}

} // namespace

int main(int argc, char** argv) {
  const std::string mode = argc > 1 ? argv[1] : "";
  if (!((mode == "pack" && argc == 2) ||
        (mode == "features" && (argc == 3 || argc == 4)) ||
        (mode == "unpack" && argc == 3) || (mode == "evaluate" && argc == 4))) {
    std::cerr << "Usage: sunfish_psv pack < positions.tsv | unpack FILE | features FILE [SKIP] | evaluate FILE WEIGHTS\n";
    return 1;
  }
#ifdef _WIN32
  if (mode != "unpack") _setmode(_fileno(stdout), _O_BINARY);
#endif
  std::ios::sync_with_stdio(false);
  std::cin.tie(nullptr);
  CoreUtil::initialize();
  Psv row;
  size_t index = 0;
  if (mode == "pack") {
    for (std::string line; std::getline(std::cin, line);) {
      if (!pack(line, row)) {
        std::cerr << "Invalid SFEN or labels at line " << index + 1 << '\n';
        return 1;
      }
      std::cout.write(reinterpret_cast<const char*>(row.bytes.data()), row.bytes.size());
      ++index;
    }
    if (!std::cin.eof()) return 1;
  } else {
    std::ifstream file(argv[2], std::ios::binary);
    auto evaluator = std::make_shared<Evaluator>(Evaluator::InitType::Zero);
    if (mode == "evaluate") {
      std::ifstream weights(argv[3], std::ios::binary);
      if (!evaluator->loadNnue(weights)) return 1;
    } else if (argc == 4) {
      std::istringstream offset(argv[3]);
      if (!(offset >> index) || !offset.eof() || index > INT64_MAX / 40 ||
          !file.seekg(static_cast<std::streamoff>(index) * 40)) return 1;
    }
    Position position;
    while (file.read(reinterpret_cast<char*>(row.bytes.data()), row.bytes.size())) {
      if (!row.unpack(position) || (mode == "unpack" && !printRow(position, row))) {
        std::cerr << argv[2] << ": invalid PSV record " << index + 1 << '\n';
        return 1;
      }
      if (mode == "evaluate") {
        std::cout << evaluator->calculateTotalScore(evaluator->calculateMaterialScore(position), position).raw() << '\n';
      }
      if (mode == "features") features(position, row, *evaluator);
      ++index;
    }
    if (!file.eof() || file.gcount()) {
      std::cerr << argv[2] << ": truncated or unreadable PSV file\n";
      return 1;
    }
  }
  std::cout.flush();
  return std::cout && index ? 0 : 1;
}
