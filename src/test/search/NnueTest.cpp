#include "test/Test.hpp"
#include "core/record/SfenParser.hpp"
#include "search/tree/Tree.hpp"
#include "search/tt/TT.hpp"
#include <sstream>

using namespace sunfish;

namespace {

std::string testWeights() {
  std::string bytes = "SF4NNUE1";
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
  ASSERT_TRUE(Nnue::load(truncated) == nullptr);
  ASSERT_TRUE(Nnue::load(trailing) == nullptr);
}

TEST(NnueTest, testSymmetry) {
  std::istringstream weights(testWeights());
  auto network = Nnue::load(weights);
  Position original, mirrored, swapped;
  ASSERT_TRUE(SfenParser::parsePosition("4k4/9/7p1/9/9/2P6/9/9/3K5 b 2Pr 1", original));
  ASSERT_TRUE(SfenParser::parsePosition("4k4/9/1p7/9/9/6P2/9/9/5K3 b 2Pr 1", mirrored));
  ASSERT_TRUE(SfenParser::parsePosition("5k3/9/9/6p2/9/9/1P7/9/4K4 w R2p 1", swapped));
  auto acc = network->refresh(original);
  auto other = network->refresh(swapped);
  ASSERT_TRUE(acc == network->refresh(mirrored));
  ASSERT_TRUE(acc[0] == other[1] && acc[1] == other[0]);
  ASSERT_EQ(network->evaluate(acc), -network->evaluate(other));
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

  Move moves[4];
  ASSERT_TRUE(SfenParser::parseMove("5d5c+", moves[0]));
  ASSERT_TRUE(SfenParser::parseMove("P*7f", moves[1]));
  ASSERT_TRUE(SfenParser::parseMove("S*4g", moves[2]));
  ASSERT_TRUE(SfenParser::parseMove("5a4a", moves[3]));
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

  for (int i = 0; i < 4; ++i) {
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
