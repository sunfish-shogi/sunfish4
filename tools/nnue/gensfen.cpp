// Self-play teachers for the evaluator selected at compile time.
#include "psv.hpp"
#ifdef SUNFISH_SEARCH_DIAGNOSTICS
#include "search/Param.hpp"
#endif
#include "core/move/MoveGenerator.hpp"
#include "core/record/Record.hpp"
#include "core/util/CoreUtil.hpp"
#include "search/util/SearchUtil.hpp"
#include <algorithm>
#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <iostream>
#include <map>
#include <mutex>
#include <random>
#include <thread>
#ifndef _WIN32
#include <sys/file.h>
#endif

using namespace sunfish;

namespace {

struct Options {
  unsigned positions = 0;
  unsigned depth = 10;
  unsigned nodes = 10000;
  unsigned probeMs = 0;
  bool checkUpdates = false;
  unsigned threads = 1;
  unsigned randomPlies = 12;
  unsigned branchInterval = 0;
  unsigned branchUntil = 0;
  unsigned maxPlies = 320;
  unsigned openingCandidates = 0;
  int openingMargin = 80;
  int seed = -1;
  std::string output, starts, probe;
  std::string weights = Evaluator::weightsFileName();
  bool resume = false;
  bool quiet = false;
  bool balanceOpenings = false;
};

bool parse(int argc, char** argv, Options& opt) {
  bool generationOnly = false;
  for (int i = 1; i < argc; ++i) {
    const std::string key = argv[i];
    if (key != "--probe" && key != "--depth" && key != "--nodes" &&
        key != "--probe-ms" && key != "--check-updates" &&
        key != "--weights" && key != "--seed") generationOnly = true;
    if (key == "--check-updates") opt.checkUpdates = true;
    else if (key == "--resume") opt.resume = true;
    else if (key == "--quiet") opt.quiet = true;
    else if (key == "--balance-openings") opt.balanceOpenings = true;
    else if (++i == argc) return false;
    else if (key == "--output") opt.output = argv[i];
    else if (key == "--starts") opt.starts = argv[i];
    else if (key == "--probe") {
      if (!*argv[i] || !opt.probe.empty()) return false;
      opt.probe = argv[i];
    }
    else if (key == "--weights") opt.weights = argv[i];
    else {
      char* end;
      const auto n = std::strtoll(argv[i], &end, 10);
      if (*end || end == argv[i] || n < 0 || n > 2147483647) return false;
      if (key == "--positions") opt.positions = n;
      else if (key == "--depth") opt.depth = n;
      else if (key == "--nodes") opt.nodes = n;
      else if (key == "--probe-ms" && n > 0) opt.probeMs = n;
      else if (key == "--threads") opt.threads = n;
      else if (key == "--random-plies") opt.randomPlies = n;
      else if (key == "--branch-interval" && n > 0) opt.branchInterval = n;
      else if (key == "--branch-until" && n > 0) opt.branchUntil = n;
      else if (key == "--opening-candidates") opt.openingCandidates = n;
      else if (key == "--opening-margin") opt.openingMargin = n;
      else if (key == "--seed") opt.seed = n;
      else if (key == "--max-plies") opt.maxPlies = n;
      else return false;
    }
  }
  if (!opt.depth || opt.depth >= PV::MaxSize) return false;
  if (!opt.probe.empty()) return !generationOnly;
  if (opt.checkUpdates || opt.probeMs) return false;
  if (opt.branchInterval || opt.branchUntil) {
    if (!opt.branchInterval || opt.branchUntil > opt.maxPlies ||
        opt.branchUntil <= opt.randomPlies || opt.branchInterval > opt.branchUntil - opt.randomPlies ||
        opt.openingCandidates < 2) return false;
  }
  return opt.positions && !opt.output.empty() &&
         (!opt.balanceOpenings || opt.openingCandidates >= 2) &&
         opt.openingCandidates <= 32 && (!opt.openingCandidates || opt.randomPlies) &&
         opt.threads > 0 && opt.threads <= 256 && opt.maxPlies <= 4096 && opt.randomPlies < opt.maxPlies;
}

volatile std::sig_atomic_t interrupted = 0;
void stop(int) { interrupted = 1; }

int side(const Position& pos) {
  return pos.getTurn() == Turn::Black ? 1 : -1;
}

// 27-point declaration. Only pieces in the enemy camp and in hand count.
bool canDeclare(const Position& pos) {
  const bool black = pos.getTurn() == Turn::Black;
  auto inCamp = [black](Square sq) {
    return black ? sq.getRank() <= 3 : sq.getRank() >= 7;
  };
  if (!inCamp(black ? pos.getBlackKingSquare() : pos.getWhiteKingSquare()) || pos.inCheck()) return false;
  auto points = [](PieceType type) {
    return type == PieceType::bishop() || type == PieceType::rook() ? 5 : 1;
  };
  int n = 0, score = 0;
  SQUARE_EACH(sq) {
    const auto pc = pos.getPieceOnBoard(sq);
    if (inCamp(sq) && !pc.isEmpty() && pc.isBlack() == black && pc.type() != PieceType::king()) {
      ++n;
      score += points(pc.type().unpromote());
    }
  }
  const auto& hand = black ? pos.getBlackHand() : pos.getWhiteHand();
  for (int i = 0; i < PieceNumber::HandNum; ++i) {
    score += points(PieceType(i)) * hand.get(PieceType(i));
  }
  return n >= 10 && score >= (black ? 28 : 27);
}

bool repeated(const Position& pos, const std::vector<SCRDetector::Data>& history, int& winner) {
  // Check all prior plies, including cycles longer than the search history buffer.
  bool us = true, them = true;
  int matches = 0;
  for (size_t n = 1; n <= history.size(); ++n) {
    const auto& past = history[history.size() - n];
    if (n % 2) us = us && past.check;
    else them = them && past.check;
    if (past.hash == pos.getHash() && ++matches == 3) {
      winner = us ? -side(pos) : them ? side(pos) : 0;
      return true;
    }
  }
  return false;
}

Move randomMove(Position& pos, std::mt19937& rng) {
  Moves moves;
  const auto check = pos.getCheckState();
  if (isCheck(check)) {
    MoveGenerator::generateEvasions(pos, check, moves);
  } else {
    MoveGenerator::generateCaptures(pos, moves);
    MoveGenerator::generateQuiets(pos, moves);
  }
  std::shuffle(moves.begin(), moves.end(), rng);
  for (Move move : moves) {
    Piece captured;
    if (pos.doMove(move, captured)) {
      pos.undoMove(move, captured);
      return move;
    }
  }
  return Move::none();
}

// Count positions after a candidate move, sharing transpositions across games.
// A collision evicts one count. This bounded table never affects search scores.
class OpeningVisits {
  struct Entry {
    Zobrist::Type hash;
    unsigned count;
  };
  std::vector<Entry> entries_;
  std::mutex mutex_;

public:
  explicit OpeningVisits(bool enabled) : entries_(enabled ? 1u << 18 : 0) {}

  bool enabled() const { return !entries_.empty(); }

  using Candidate = std::pair<Move, Zobrist::Type>;

  Move select(std::vector<Candidate>& candidates, std::mt19937& rng) {
    std::lock_guard<std::mutex> lock(mutex_);
    unsigned minimum = 0;
    size_t tied = 0;
    for (const auto& candidate : candidates) {
      const auto hash = candidate.second;
      const auto& entry = entries_[hash % entries_.size()];
      const unsigned count = entry.hash == hash ? entry.count : 0;
      if (!tied || count < minimum) {
        minimum = count;
        tied = 0;
      }
      if (count == minimum) candidates[tied++] = candidate;
    }
    const auto& chosen = candidates[std::uniform_int_distribution<size_t>(0, tied - 1)(rng)];
    entries_[chosen.second % entries_.size()] = {chosen.second, minimum + 1};
    return chosen.first;
  }
};

// MultiPV may report a partial next iteration when the node limit fires.
// Only sample from the depth returned by the completed search.
class OpeningLines : public SearchHandler {
public:
  void onStart(const Searcher&) override { lines_.clear(); }
  void onFailLow(const Searcher&, const PV&, float, int, Score) override {}
  void onFailHigh(const Searcher&, const PV&, float, int, Score) override {}
  void onIterateEnd(const Searcher&, float, int) override {}

  void onUpdatePV(const Searcher&, const PV& pv, float, int depth, Score score, int rank) override {
    if (rank == 1) lines_[depth].clear();
    if (pv.size()) lines_[depth].emplace_back(pv.getMove(0), score.raw());
  }

  Move choose(const SearchResult& best, int margin, std::mt19937& rng,
              Position& position, OpeningVisits& visits) const {
    auto it = lines_.find(best.depth);
    if (it == lines_.end()) return best.move;
    const auto& lines = it->second;
    size_t count = 0;
    for (const auto& line : lines) {
      if (std::abs(line.second) >= Score::Mate || best.score.raw() - line.second > margin) break;
      ++count;
    }
    if (!count) return best.move;
    if (!visits.enabled()) {
      return lines[std::uniform_int_distribution<size_t>(0, count - 1)(rng)].first;
    }
    std::vector<OpeningVisits::Candidate> candidates;
    candidates.reserve(count);
    for (size_t i = 0; i < count; ++i) {
      const Move move = lines[i].first;
      Piece captured;
      if (!position.doMove(move, captured)) continue;
      candidates.emplace_back(move, position.getHash());
      position.undoMove(move, captured);
    }
    return candidates.empty() ? best.move : visits.select(candidates, rng);
  }

private:
  std::map<int, std::vector<std::pair<Move, int>>> lines_;
};

struct Start {
  Position position;
  unsigned ply;
};

bool sample(Searcher& searcher, Position pos, unsigned ply, const Options& opt, std::vector<Psv>& rows) {
  auto move = searcher.getResult().move;
  int score = searcher.getResult().score.raw();
  if (opt.quiet) {
    searcher.search(pos, 0);
    const auto& line = searcher.getResult();
    if (std::abs(line.score.raw()) >= Score::Mate) return true;
    for (unsigned i = 0; i < line.pv.size(); ++i) {
      Piece captured;
      if (!pos.doMove(line.pv.getMove(i), captured)) return false;
      ++ply;
    }
    // A tactical continuation need not match the deeper root PV. Search the
    // actual leaf for its own label, keeping the game move in play() intact.
    if (line.pv.size()) {
      if (canDeclare(pos)) return true;
      searcher.idsearch(pos, opt.depth * Searcher::Depth1Ply);
      score = searcher.getResult().score.raw();
      move = searcher.getResult().move;
      if (std::abs(score) >= Score::Mate || move.isNone()) return true;
    }
  }
  rows.emplace_back();
  return rows.back().pack(pos, score, move, ply);
}

bool play(const Options& opt, const Start& start, Searcher& searcher,
          std::mt19937& rng, OpeningVisits& visits, std::vector<Psv>& rows, const std::atomic<bool>& finished) {
  Record game;
  game.initialPosition = start.position;
  Position pos = start.position;
  std::vector<SCRDetector::Data> history;
  searcher.clean();
  OpeningLines lines;
  int winner = 0;
  for (unsigned n = 0; n <= opt.maxPlies; ++n) {
    if (finished || interrupted) return false;
    if (repeated(pos, history, winner)) break;
    if (canDeclare(pos)) {
      winner = side(pos);
      break;
    }
    if (n == opt.maxPlies) {
      if (pos.isMate()) winner = -side(pos);
      break;
    }
    Move move;
    // After the initial prefix, sample alternatives only on scheduled plies.
    const bool opening = n < opt.randomPlies ||
        (opt.branchInterval && n < opt.branchUntil &&
         (n + 1 - opt.randomPlies) % opt.branchInterval == 0);
    if (opening && !opt.openingCandidates) {
      move = randomMove(pos, rng);
    } else {
      const auto normal = searcher.getConfig();
      if (opening) {
        auto config = normal;
        config.multiPV = opt.openingCandidates;
        searcher.setConfig(config);
        searcher.setHandler(&lines);
      }
      searcher.idsearch(pos, opt.depth * Searcher::Depth1Ply, &game);
      if (opening) {
        searcher.setHandler(nullptr);
        searcher.setConfig(normal);
      }
      const auto& result = searcher.getResult();
      move = result.move;
      if (std::abs(result.score.raw()) >= Score::Mate) {
        winner = result.score.raw() > 0 ? side(pos) : -side(pos);
        break;
      }
      // Keep the best move and its score as the teacher even when playing an alternative.
      if (opening && !move.isNone()) {
        move = lines.choose(result, opt.openingMargin, rng, pos, visits);
      }
      if (!move.isNone() && !sample(searcher, pos, start.ply + n, opt, rows)) return false;
    }
    if (move.isNone()) {
      winner = -side(pos);
      break;
    }
    history.push_back({pos.getHash(), pos.inCheck()});
    Piece captured;
    if (!pos.doMove(move, captured)) return false;
    game.moveList.push_back(move);
  }
  for (auto& row : rows) row.setResult((row.bytes[0] & 1) ? -winner : winner);
  return true;
}

std::shared_ptr<Evaluator> loadTeacher(const Options& opt) {
  auto evaluator = std::make_shared<Evaluator>(Evaluator::InitType::Zero);
#if SUNFISH_USE_NNUE
  std::ifstream weights(opt.weights, std::ios::binary);
  const bool loaded = evaluator->loadNnue(weights);
#else
  const bool loaded = load(opt.weights.c_str(), *evaluator);
#endif
  if (!loaded) {
    std::cerr << "Cannot load teacher weights: " << opt.weights << '\n';
    return nullptr;
  }
  return evaluator;
}

void configure(Searcher& searcher, const Options& opt) {
  auto config = searcher.getConfig();
  config.maximumTimeMs = config.optimumTimeMs = SearchConfig::InfinityTime;
  config.maximumNodes = opt.nodes;
  if (opt.probeMs) {
    config.maximumTimeMs = opt.probeMs;
    // Keep the last completed iteration even when only a time limit is requested.
    if (!opt.nodes) config.maximumNodes = UINT64_MAX;
  }
  searcher.setConfig(config);
  searcher.ttResizeMB(8);
}

// Check raw state before the evaluation cache can mask an incorrect update.
bool checkUpdates(Position& pos, const Evaluator& evaluator, unsigned& checked) {
  Moves moves;
  const auto check = pos.getCheckState();
  if (isCheck(check)) {
    MoveGenerator::generateEvasions(pos, check, moves);
  } else {
    MoveGenerator::generateCaptures(pos, moves);
    MoveGenerator::generateQuiets(pos, moves);
  }
  const auto material = evaluator.calculateMaterialScore(pos);
#if SUNFISH_USE_NNUE
  const auto parent = evaluator.nnue().refresh(pos);
#endif
  for (Move move : moves) {
    Piece captured;
    if (!pos.doMove(move, captured)) continue;
    const auto updated = evaluator.calculateMaterialScoreDiff(material, pos, move, captured);
    bool matches = updated == evaluator.calculateMaterialScore(pos);
#if SUNFISH_USE_NNUE
    auto child = parent;
    evaluator.nnue().update(child, pos, move, captured);
    matches = matches && child == evaluator.nnue().refresh(pos);
#endif
    pos.undoMove(move, captured);
    if (!matches) {
      std::cerr << "Incremental mismatch for " << move.toStringSFEN() << " at ";
      return false;
    }
    ++checked;
  }
  return true;
}

#ifdef SUNFISH_SEARCH_DIAGNOSTICS
// Single-PV probe only. An interrupted iteration can also emit a PV update.
class ProbeTrace : public SearchHandler {
public:
  unsigned high = 0, low = 0;
  std::vector<std::pair<int, Move>> moves;

  void onStart(const Searcher&) override {
    high = low = 0;
    moves.clear();
  }
  void onFailLow(const Searcher&, const PV&, float, int, Score) override { ++low; }
  void onFailHigh(const Searcher&, const PV&, float, int, Score) override { ++high; }
  void onIterateEnd(const Searcher&, float, int) override {}
  void onUpdatePV(const Searcher&, const PV& pv, float, int depth, Score, int rank) override {
    if (rank == 1 && pv.size()) moves.emplace_back(depth, pv.getMove(0));
  }

  void print(const SearchInfo& info, int completed) const {
    unsigned attempts = high + low;
    for (const auto& item : moves) {
      if (item.first <= completed && item.first >= ASP_MIN_DEPTH * Searcher::Depth1Ply) ++attempts;
    }
    std::cout << '\t' << info.quiesNodes << '\t' << info.nullAttempts << '\t' << info.nullMovePruning
              << '\t' << info.lmrAttempts << '\t' << info.lmrResearches << '\t' << attempts
              << '\t' << high << '\t' << low << '\t';
    for (const auto& item : moves) {
      if (item.first <= completed) {
        std::cout << item.first / Searcher::Depth1Ply << ':' << item.second.toStringSFEN() << ',';
      }
    }
  }
};
#endif

// Compare settings on identical roots without game history or TT carry-over.
// Report total search work, including any abandoned final iteration.
bool probe(const Options& opt) {
  auto evaluator = loadTeacher(opt);
  if (!evaluator) return false;
  Searcher searcher(evaluator);
  configure(searcher, opt);
  std::ifstream input(opt.probe, std::ios::binary);
#ifdef SUNFISH_SEARCH_DIAGNOSTICS
  ProbeTrace trace;
  searcher.setHandler(&trace);
#endif
  std::cout << "index\tply\tdepth\tnodes\tcpu_ms\twall_ms\tscore\tmove\tstatus\tstatic_black\tchecked\tmove16";
#ifdef SUNFISH_SEARCH_DIAGNOSTICS
  std::cout << "\tqnodes\tnull_attempts\tnull_cuts\tlmr_attempts\tlmr_researches"
               "\tasp_attempts\tasp_high\tasp_low\titerations";
#endif
  std::cout << '\n';
  const unsigned seed = opt.seed < 0 ? 42 : opt.seed;
  unsigned index = 0;
  Psv row;
  while (input.read(reinterpret_cast<char*>(row.bytes.data()), row.bytes.size())) {
    if (interrupted) return false;
    Position pos;
    if (!row.unpack(pos)) {
      std::cerr << "Invalid PSV record " << index + 1 << '\n';
      return false;
    }
    pos.doNullMove();
    const bool invalid = pos.inCheck();
    pos.undoNullMove();
    if (invalid) {
      std::cerr << "Opponent in check at PSV record " << index + 1 << '\n';
      return false;
    }
    unsigned checked = 0;
    if (opt.checkUpdates && !checkUpdates(pos, *evaluator, checked)) {
      std::cerr << "PSV record " << index + 1 << '\n';
      return false;
    }
    const auto score = evaluator->calculateTotalScore(evaluator->calculateMaterialScore(pos), pos);
    searcher.clean();
    searcher.setRootMoveSeed(seed + index);
    std::cout << index++ << '\t' << row.ply() << '\t';
    if (canDeclare(pos)) {
      std::cout << "0\t0\t0\t0\t0\tnone\tdeclare\t" << score.raw() << '\t' << checked << "\t0";
#ifdef SUNFISH_SEARCH_DIAGNOSTICS
      std::cout << "\t0\t0\t0\t0\t0\t0\t0\t0\t";
#endif
      std::cout << '\n';
      continue;
    }
    const auto start = std::chrono::steady_clock::now();
    const auto cpu = std::clock();
    searcher.idsearch(pos, opt.depth * Searcher::Depth1Ply);
    const auto ticks = std::clock() - cpu;
    const std::chrono::duration<double, std::milli> wall = std::chrono::steady_clock::now() - start;
    const auto& result = searcher.getResult();
    const auto& info = searcher.getInfo();
    const bool terminal = result.move.isNone();
    const char* status = terminal ? "terminal" :
                         std::abs(result.score.raw()) >= Score::Mate ? "mate" : "ok";
    std::cout << result.depth / Searcher::Depth1Ply << '\t' << info.nodes + info.quiesNodes
              << '\t' << 1000.0 * ticks / CLOCKS_PER_SEC << '\t' << wall.count()
              << '\t' << result.score.raw() << '\t' << (terminal ? "none" : result.move.toStringSFEN())
              << '\t' << status << '\t' << score.raw() << '\t' << checked
              << '\t' << Psv::encodeMove(result.move);
#ifdef SUNFISH_SEARCH_DIAGNOSTICS
    trace.print(info, result.depth);
#endif
    std::cout << '\n';
  }
  if (!index || !input.eof() || input.gcount()) {
    std::cerr << "Empty, truncated or unreadable PSV file: " << opt.probe << '\n';
    return false;
  }
  std::cout.flush();
  return !!std::cout;
}

bool generate(const Options& opt, FILE* file, unsigned written, const std::vector<Start>& starts) {
  std::mutex output;
  OpeningVisits visits(opt.balanceOpenings);
  std::atomic<bool> finished{written >= opt.positions};
  std::atomic<bool> failed{false};
  const unsigned initial = written;
  const auto start = std::chrono::steady_clock::now();
  auto worker = [&](unsigned index) {
    // Each game worker owns its mutable evaluation cache and search state.
    auto evaluator = loadTeacher(opt);
    if (!evaluator) {
      failed = finished = true;
      return;
    }
    Searcher searcher(evaluator);
    configure(searcher, opt);
    const unsigned seed = opt.seed < 0 ? std::random_device{}() : static_cast<unsigned>(opt.seed);
    std::seed_seq seeds{seed, index, initial};
    std::mt19937 rng(seeds);
    searcher.setRootMoveSeed(rng());
    std::uniform_int_distribution<size_t> choose(0, starts.size() - 1);
    unsigned emptyGames = 0;
    while (!finished && !interrupted) {
      std::vector<Psv> rows;
      const bool ok = play(opt, starts[choose(rng)], searcher, rng, visits, rows, finished);
      std::lock_guard<std::mutex> lock(output);
      if (finished || interrupted) break;
      if (!ok || (rows.empty() && ++emptyGames >= 32)) {
        std::cerr << "Invalid game or no usable samples. Check starting positions and limits.\n";
        failed = finished = true;
        break;
      }
      if (rows.empty()) continue;
      emptyGames = 0;
      const auto count = std::min<size_t>(rows.size(), opt.positions - written);
      static_assert(sizeof(Psv) == 40, "PSV must have no implicit padding");
      if (std::fwrite(rows.data(), sizeof(Psv), count, file) != count || std::fflush(file)) {
        std::cerr << "Failed to write " << opt.output << '\n';
        failed = finished = true;
        break;
      }
      written += count;
      finished = written == opt.positions;
      if (finished || written / 10000 != (written - count) / 10000) {
        const std::chrono::duration<double> elapsed = std::chrono::steady_clock::now() - start;
        std::cerr << written << '/' << opt.positions << " positions, "
                  << (written - initial) / elapsed.count() << " positions/s\n";
      }
    }
  };

  std::vector<std::thread> workers;
  for (unsigned i = 0; i < opt.threads; ++i) workers.emplace_back(worker, i);
  for (auto& thread : workers) thread.join();
  if (interrupted) std::cerr << "Stopped after " << written << " positions. Use --resume to continue.\n";
  return !failed && !interrupted;
}

} // namespace

int main(int argc, char** argv) {
  Options opt;
  if (!parse(argc, argv, opt)) {
    std::cerr << "Usage: sunfish_gensfen --probe FILE [--probe-ms N] [--check-updates] [--weights FILE] [--seed 42] [--depth 10] [--nodes 10000]\n"
                 "       sunfish_gensfen --positions N --output FILE [--weights FILE] [--starts SFEN_FILE]\n"
                 "  [--depth 10] [--nodes 10000] [--threads 1] [--random-plies 12] [--max-plies 320]\n"
                 "  [--branch-interval N --branch-until N]\n"
                 "  [--opening-candidates 0] [--opening-margin 80] [--balance-openings] [--seed N] [--quiet] [--resume]\n";
    return 1;
  }
  CoreUtil::initialize();
  SearchUtil::initialize();
  if (!opt.probe.empty()) return probe(opt) ? 0 : 1;
  std::vector<Start> starts;
  if (opt.starts.empty()) {
    starts.push_back({Position(Position::Handicap::Even), 1});
  } else {
    std::ifstream input(opt.starts);
    for (std::string line; std::getline(input, line);) {
      Start start;
      if (!parseStart(line, start.position, start.ply) || start.ply + opt.maxPlies + PV::MaxSize > 65535) {
        std::cerr << "Invalid starting position at line " << starts.size() + 1 << '\n';
        return 1;
      }
      starts.push_back(start);
    }
    if (!input.eof() || starts.empty()) {
      std::cerr << "Cannot read starts from " << opt.starts << '\n';
      return 1;
    }
  }

  std::signal(SIGINT, stop);
  std::signal(SIGTERM, stop);
  auto file = std::unique_ptr<FILE, decltype(&std::fclose)>(
      std::fopen(opt.output.c_str(), opt.resume ? "r+b" : "wbx"), std::fclose);
  if (!file) {
    std::cerr << "Cannot open " << opt.output << ". Use --resume for an existing PSV file.\n";
    return 1;
  }
#ifndef _WIN32
  if (flock(fileno(file.get()), LOCK_EX | LOCK_NB)) {
    std::cerr << "Output is locked by another writer\n";
    return 1;
  }
#endif
  unsigned written = 0;
  if (opt.resume) {
    Psv row;
    Position position;
    size_t bytes;
    while ((bytes = std::fread(row.bytes.data(), 1, 40, file.get())) == 40) {
      if (!row.unpack(position) || ++written > opt.positions) {
        std::cerr << "Invalid PSV or existing size exceeds target\n";
        return 1;
      }
    }
    if (std::ferror(file.get()) || bytes || std::fseek(file.get(), 0, SEEK_CUR)) {
      std::cerr << "Truncated or unreadable PSV file\n";
      return 1;
    }
  }
  if (written == opt.positions) return 0;
  return generate(opt, file.get(), written, starts) ? 0 : 1;
}
