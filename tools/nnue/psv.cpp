#include "psv.hpp"
#include "core/record/SfenParser.hpp"
#include <algorithm>
#include <sstream>

namespace sunfish {
namespace {

// Prefixes are stored least-significant bit first. A hand piece omits the
// leading occupied bit and has a zero promotion bit (except for gold).
struct Code { unsigned bits, width, count, drop; };
constexpr Code Codes[] = {
  {1, 2, 18, 1}, {3, 4, 4, 2}, {11, 4, 4, 3}, {7, 4, 4, 4},
  {15, 5, 4, 7}, {31, 6, 2, 5}, {63, 6, 2, 6},
};

struct Writer {
  uint8_t* bytes;
  unsigned offset = 0;

  explicit Writer(uint8_t* data) : bytes(data) {}

  void put(unsigned value, unsigned width) {
    for (unsigned i = 0; i < width && offset < 256; ++i, ++offset) {
      bytes[offset / 8] |= ((value >> i) & 1) << (offset % 8);
    }
  }

  void piece(Piece pc, bool hand) {
    const auto type = pc.type().unpromote().raw();
    const auto code = Codes[type];
    put(code.bits >> hand, code.width - hand);
    if (type != PieceNumber::Gold) put(pc.isPromoted(), 1);
    put(!pc.isBlack(), 1);
  }
};

struct Reader {
  const uint8_t* bytes;
  unsigned offset = 0;

  explicit Reader(const uint8_t* data) : bytes(data) {}

  unsigned get(unsigned width) {
    unsigned value = 0;
    for (unsigned i = 0; i < width; ++i, ++offset) {
      if (offset < 256) value |= ((bytes[offset / 8] >> (offset % 8)) & 1) << i;
    }
    return value;
  }

  bool piece(bool hand, Piece& pc) {
    if (!hand && !get(1)) {
      pc = Piece::empty();
      return true;
    }
    unsigned prefix = 1;
    for (unsigned width = 2; width <= 6; ++width) {
      prefix |= get(1) << (width - 1);
      for (int type = 0; type < PieceNumber::HandNum; ++type) {
        if (Codes[type].width != width || Codes[type].bits != prefix) continue;
        const bool promotion = type != PieceNumber::Gold && get(1);
        if (hand && promotion) return false;
        pc = get(1) ? PieceType(type).white() : PieceType(type).black();
        if (promotion) pc = pc.promote();
        return offset <= 256;
      }
    }
    return false;
  }
};

bool fullSet(const Position& position) {
  unsigned count[8] = {};
  for (auto pc : position.getBoard()) {
    if (!pc.isEmpty()) ++count[pc.type().unpromote().raw()];
  }
  for (int i = 0; i < PieceNumber::HandNum; ++i) {
    count[i] += position.getBlackHandPieceCount(PieceType(i)) +
                position.getWhiteHandPieceCount(PieceType(i));
    if (count[i] != Codes[i].count) return false;
  }
  return count[7] == 2 && position.getBlackKingSquare().isStrictValid() &&
         position.getWhiteKingSquare().isStrictValid();
}

} // namespace

unsigned Psv::encodeMove(Move move) {
  if (move.isNone()) return 0;
  const auto to = move.to().hsym().raw();
  if (move.isDrop()) return to | (Codes[move.droppingPieceType().raw()].drop << 7) | 0x4000;
  return to | (move.from().hsym().raw() << 7) | (move.isPromotion() ? 0x8000 : 0);
}

bool Psv::pack(const Position& pos, int score, Move move, unsigned ply) {
  if (!fullSet(pos) || score < -32768 || score > 32767 || ply > 65535) return false;
  bytes.fill(0);
  Writer writer(bytes.data());
  writer.put(pos.getTurn() == Turn::White, 1);
  writer.put(pos.getBlackKingSquare().hsym().raw(), 7);
  writer.put(pos.getWhiteKingSquare().hsym().raw(), 7);
  for (int i = 0; i < Square::N; ++i) {
    const auto pc = pos.getPieceOnBoard(Square(i).hsym());
    if (pc.isEmpty()) writer.put(0, 1);
    else if (pc.type() != PieceType::king()) writer.piece(pc, false);
  }
  for (bool black : {true, false}) {
    const auto& hand = black ? pos.getBlackHand() : pos.getWhiteHand();
    for (int i = 0; i < PieceNumber::HandNum; ++i) {
      const PieceType type(i);
      for (int n = 0; n < hand.get(type); ++n) {
        writer.piece(black ? type.black() : type.white(), true);
      }
    }
  }
  const unsigned encoded = encodeMove(move);
  bytes[32] = score;
  bytes[33] = static_cast<uint16_t>(score) >> 8;
  bytes[34] = encoded;
  bytes[35] = encoded >> 8;
  bytes[36] = ply;
  bytes[37] = ply >> 8;
  return writer.offset == 256;
}

bool Psv::unpack(Position& position) const {
  Reader reader(bytes.data());
  MutablePosition mp;
  mp.turn = reader.get(1) ? Turn::White : Turn::Black;
  const unsigned black = reader.get(7);
  const unsigned white = reader.get(7);
  if (black >= 81 || white >= 81 || black == white || std::abs(result()) > 1) return false;
  unsigned counts[7] = {};
  for (unsigned i = 0; i < 81; ++i) {
    auto& pc = mp.board[Square(i).hsym().raw()];
    if (i == black) pc = Piece::blackKing();
    else if (i == white) pc = Piece::whiteKing();
    else if (!reader.piece(false, pc)) return false;
    else if (!pc.isEmpty()) ++counts[pc.type().unpromote().raw()];
  }
  while (reader.offset < 256) {
    Piece pc;
    if (!reader.piece(true, pc)) return false;
    const auto type = pc.type().raw();
    if (++counts[type] > Codes[type].count) return false;
    (pc.isBlack() ? mp.blackHand : mp.whiteHand).inc(pc.type());
  }
  for (int i = 0; i < 7; ++i) {
    if (counts[i] != Codes[i].count) return false;
  }
  if (reader.offset != 256) return false;
  position.initialize(mp);
  return true;
}

int Psv::score() const { return static_cast<int16_t>(bytes[32] | (bytes[33] << 8)); }
unsigned Psv::move() const { return bytes[34] | (bytes[35] << 8); }
unsigned Psv::ply() const { return bytes[36] | (bytes[37] << 8); }
int Psv::result() const { return static_cast<int8_t>(bytes[38]); }
void Psv::setResult(int outcome) { bytes[38] = static_cast<uint8_t>(outcome); }

bool parseStart(const std::string& sfen, Position& position, unsigned& ply) {
  std::istringstream input(sfen);
  std::string board, side, hand, extra;
  if (!(input >> board >> side >> hand >> ply) || (input >> extra) || ply > 65535) return false;
  // Check row widths and hand bounds before passing external input to the SFEN parser.
  int width = 0;
  if (std::count(board.begin(), board.end(), 'K') != 1 ||
      std::count(board.begin(), board.end(), 'k') != 1) return false;
  for (size_t i = 0; i < board.size(); ++i) {
    const char c = board[i];
    if (c == '+' && (i + 1 == board.size() ||
        std::string("PLNSBRplnsbr").find(board[i + 1]) == std::string::npos)) return false;
    if (c == '/') {
      if (width != 9) return false;
      width = 0;
    } else if (c != '+') {
      width += c >= '1' && c <= '9' ? c - '0' : 1;
      if (width > 9) return false;
    }
  }
  if (hand != "-") {
    unsigned count = 0;
    bool seen[14] = {};
    for (char c : hand) {
      if (c >= '0' && c <= '9') {
        count = 10 * count + c - '0';
        if (count == 0 || count > 18) return false;
      } else {
        const auto type = std::string("PLNSGBRplnsgbr").find(c);
        if (type == std::string::npos || seen[type] || count > Codes[type % 7].count) return false;
        seen[type] = true;
        count = 0;
      }
    }
    if (count) return false;
  }
  if (!SfenParser::parsePosition(sfen, position) || !fullSet(position)) return false;
  position.doNullMove();
  const bool invalid = position.inCheck();
  position.undoNullMove();
  return !invalid;
}

} // namespace sunfish
