#include "test/Test.hpp"
#include "core/record/SfenParser.hpp"
#include "search/tree/Tree.hpp"
#include "search/tt/TT.hpp"
#include <sstream>

using namespace sunfish;

namespace {

std::string testWeights() {
  std::string bytes = Nnue::weightMagic();
  for (int i = 0; i < (Nnue::FeatureCount + 2) * Nnue::HiddenSize; ++i) {
    bytes.push_back(static_cast<char>((i * 13 + i / 19) % 23 - 9));
  }
  return bytes;
}

} // namespace

TEST(NnueTest, testWeightsFormat) {
  auto bytes = testWeights();
  std::istringstream valid(bytes);
  std::istringstream badHeader("bad" + bytes.substr(3));
  std::istringstream truncated(bytes.substr(0, bytes.size() - 1));
  std::istringstream trailing(bytes + "x");
  ASSERT_TRUE(Nnue::load(valid) != nullptr);
  ASSERT_TRUE(Nnue::load(badHeader) == nullptr);
  for (char version : {'1', '2', '3', '4', '5', '6'}) {
    if (version == bytes[7]) {
      continue;
    }
    auto other = bytes;
    other[7] = version;
    std::istringstream otherModel(other);
    ASSERT_TRUE(Nnue::load(otherModel) == nullptr);
  }
  ASSERT_TRUE(Nnue::load(truncated) == nullptr);
  ASSERT_TRUE(Nnue::load(trailing) == nullptr);
}

TEST(NnueTest, testPerspectiveSymmetry) {
  std::istringstream weights(testWeights());
  auto network = Nnue::load(weights);
  Position original, swapped;
  ASSERT_TRUE(SfenParser::parsePosition("4k4/9/7p1/9/9/2P6/9/9/3K5 b 2Pr 1", original));
  ASSERT_TRUE(SfenParser::parsePosition("5k3/9/9/6p2/9/9/1P7/9/4K4 w R2p 1", swapped));
  auto acc = network->refresh(original);
  auto other = network->refresh(swapped);
#if !SUNFISH_NNUE_KING_RELATIVE && !SUNFISH_NNUE_MIRRORED_HALF_KP
  Position mirrored;
  ASSERT_TRUE(SfenParser::parsePosition("4k4/9/1p7/9/9/6P2/9/9/5K3 b 2Pr 1", mirrored));
  ASSERT_TRUE(acc == network->refresh(mirrored));
#endif
  ASSERT_TRUE(acc[0] == other[1] && acc[1] == other[0]);
  ASSERT_EQ(network->evaluate(acc), -network->evaluate(other));
}

#if SUNFISH_NNUE_KING_RELATIVE
TEST(NnueTest, testFeatureLayout) {
  std::string bytes = Nnue::weightMagic();
  const auto inputStart = bytes.size() + Nnue::HiddenSize;
  bytes.resize(bytes.size() + (Nnue::FeatureCount + 2) * Nnue::HiddenSize, 0);
  auto setWeight = [&](int row, char weight) {
    bytes[inputStart + row * Nnue::HiddenSize] = weight;
  };

  // A Black rook on 1a. Black's king is on 1i and White's king on 9a.
  setWeight(6 * 81 + 72, 1); // Black view sees a friendly rook at 1a.
  setWeight((14 + 6) * 81 + 8, 2); // White view sees an enemy rook at 9i.
  setWeight(2268 + (6 * 17 + 8) * 17, 3); // Offset (0, -8) in Black's view.
  setWeight(2268 + ((13 + 6) * 17) * 17 + 8, 4); // Offset (-8, 0) in White's view.
  const auto hands = 2268 + 2 * 13 * 17 * 17;
  setWeight(hands, 5); // At least one friendly pawn.
  setWeight(hands + 1, 6); // At least two friendly pawns.
  setWeight(hands + 2, 100); // At least three friendly pawns.
  setWeight(hands + 38, 7); // At least one enemy pawn.
  setWeight(hands + 39, 8); // At least two enemy pawns.

  std::istringstream weights(bytes);
  auto network = Nnue::load(weights);
  ASSERT_TRUE(network != nullptr);
  Position position;
  ASSERT_TRUE(SfenParser::parsePosition("k7R/9/9/9/9/9/9/9/8K w 2Pp 1", position));
  const auto accumulator = network->refresh(position);
  ASSERT_EQ(22, accumulator[0][0]);
  ASSERT_EQ(26, accumulator[1][0]);
}
#endif

#if SUNFISH_NNUE_MIRRORED_HALF_KP
TEST(NnueTest, testHalfKpLayout) {
  std::string bytes = Nnue::weightMagic();
  const auto inputStart = bytes.size() + Nnue::HiddenSize;
  bytes.resize(bytes.size() + (Nnue::FeatureCount + 2) * Nnue::HiddenSize, 0);
  ASSERT_EQ(8 + 69032 * Nnue::HiddenSize, bytes.size());

  // Both kings normalize to 9i (square 8). The rook is on 9a from Black's
  // normalized view and 1i from White's normalized view.
  const int base = 8 * 1534;
  auto set = [&](int row, char weight) {
    bytes[inputStart + (base + row) * Nnue::HiddenSize] = weight;
  };
  set(76 + 6 * 81, 1);
  set(76 + (9 + 6) * 81 + 80, 2);
  set(0, 5);
  set(1, 6);
  set(38, 7);
  set(39, 8);
  std::istringstream weights(bytes);
  auto network = Nnue::load(weights);
  ASSERT_TRUE(network != nullptr);
  Position position;
  ASSERT_TRUE(SfenParser::parsePosition("k7R/9/9/9/9/9/9/9/8K w 2Pp 1", position));
  const auto accumulator = network->refresh(position);
  ASSERT_EQ(19, accumulator[0][0]);
  ASSERT_EQ(22, accumulator[1][0]);
}

TEST(NnueTest, testHalfKpMirrorsWholePosition) {
  std::istringstream weights(testWeights());
  auto network = Nnue::load(weights);
  Position position, reflected;
  ASSERT_TRUE(SfenParser::parsePosition("1k7/9/7p1/9/9/2P6/9/9/5K3 b 2Pr 1", position));
  ASSERT_TRUE(SfenParser::parsePosition("7k1/9/1p7/9/9/6P2/9/9/3K5 b 2Pr 1", reflected));
  ASSERT_TRUE(network->refresh(position) == network->refresh(reflected));
}
#endif

TEST(NnueTest, testKingCapture) {
  std::istringstream weights(testWeights());
  auto network = Nnue::load(weights);
  Position position;
  ASSERT_TRUE(SfenParser::parsePosition("4k4/9/9/9/9/9/9/4+p4/4K4 b 2P 1", position));
  const auto original = network->refresh(position);
  auto accumulator = original;
  Move move;
  Piece captured;
  ASSERT_TRUE(SfenParser::parseMove("5i5h", move));
  ASSERT_TRUE(position.doMove(move, captured));
  ASSERT_EQ(Piece::whiteTokin(), captured);
  network->update(accumulator, position, move, captured);
  ASSERT_TRUE(network->refresh(position) == accumulator);
  position.undoMove(move, captured);
  ASSERT_TRUE(network->refresh(position) == original);
}

TEST(NnueTest, testSearchAccumulator) {
  auto evaluator = std::unique_ptr<Evaluator>(new Evaluator(Evaluator::InitType::Zero));
  std::istringstream weights(testWeights());
  ASSERT_TRUE(evaluator->loadNnue(weights));
  ASSERT_TRUE(evaluator->dataSourceType() == Evaluator::DataSourceType::Nnue);
  const auto& network = evaluator->nnue();

  // A pawn captures a promoted silver while promoting. White drops a pawn,
  // then Black drops the captured silver from a hand that already held one.
  Position position;
  ASSERT_TRUE(SfenParser::parsePosition(
      "4k4/9/4+s4/4P4/9/9/9/9/4K4 b S2p 1", position));
  Tree tree;
  TT tt;
  initializeTree(tree, position, *evaluator, nullptr);
  const auto root = network.refresh(position);
  ASSERT_TRUE(root == tree.nodes[0].nnueAccumulator);

  auto checkEvaluation = [&]() {
    auto& node = tree.nodes[tree.ply];
    ASSERT_TRUE(network.refresh(tree.position) == node.nnueAccumulator);
    auto score = node.materialScore + evaluator->calculatePositionalScore(tree.position);
    auto expected = tree.position.getTurn() == Turn::Black ? score : -score;
    ASSERT_EQ(expected, calculateStandPat(tree, *evaluator));
  };
  checkEvaluation();

  Move moves[5];
  ASSERT_TRUE(SfenParser::parseMove("5d5c+", moves[0]));
  ASSERT_TRUE(SfenParser::parseMove("P*7f", moves[1]));
  ASSERT_TRUE(SfenParser::parseMove("S*4g", moves[2]));
  ASSERT_TRUE(SfenParser::parseMove("5a4a", moves[3]));
  ASSERT_TRUE(SfenParser::parseMove("5i4i", moves[4]));
  for (auto& move : moves) {
    ASSERT_TRUE(doMove<false>(tree, move, *evaluator, tt));
    checkEvaluation();
  }
  const auto score = calculateStandPat(tree, *evaluator);
  doNullMove(tree, tt);
  checkEvaluation();
  ASSERT_EQ(-score, calculateStandPat(tree, *evaluator));
  undoNullMove(tree);
  ASSERT_EQ(score, calculateStandPat(tree, *evaluator));

  for (int i = 0; i < 5; ++i) {
    undoMove<false>(tree);
    checkEvaluation();
  }
  ASSERT_EQ(0, tree.ply);
  ASSERT_TRUE(root == tree.nodes[0].nnueAccumulator);
  ASSERT_TRUE(position.getHash() == tree.position.getHash());

  std::istringstream invalid("invalid");
  ASSERT_FALSE(evaluator->loadNnue(invalid));
  ASSERT_TRUE(root == network.refresh(position));
  evaluator->initializeZero();
  ASSERT_TRUE(evaluator->dataSourceType() == Evaluator::DataSourceType::Zero);
  ASSERT_EQ(Score::zero(), evaluator->calculatePositionalScore(position));
}
