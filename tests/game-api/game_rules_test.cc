#include <gtest/gtest.h>

#include <algorithm>
#include <initializer_list>
#include <stdexcept>
#include <utility>
#include <vector>

#include "shls/game_rules.h"

using namespace mini_checkers;

Position PositionWith(std::initializer_list<std::pair<Cell, char>> pieces,
                      Side turn = Side::kWhite) {
  Position position{std::string(64, '.'), turn};
  for (const auto& [cell, piece] : pieces) position.board[CellIndex(cell)] = piece;
  return position;
}

TEST(GameRules, InitialPosition) {
  const Position position{InitialBoard()};
  ASSERT_EQ(position.board.size(), 64);
  EXPECT_EQ(std::count(position.board.begin(), position.board.end(), 'w'), 12);
  EXPECT_EQ(std::count(position.board.begin(), position.board.end(), 'b'), 12);
  EXPECT_EQ(LegalMoves(position).size(), 7);
}

TEST(GameRules, MoveAndTurn) {
  const Position position{InitialBoard()};
  EXPECT_FALSE(ValidateMove(position, {5, 0}, {4, 1}));
  EXPECT_TRUE(ValidateMove(position, {5, 0}, {3, 2}));
  EXPECT_THROW(ApplyMove(position, {5, 0}, {3, 2}), std::invalid_argument);
  const auto move = ApplyMove(position, {5, 0}, {4, 1});
  EXPECT_EQ(move.position.board[CellIndex({5, 0})], '.');
  EXPECT_EQ(move.position.board[CellIndex({4, 1})], 'w');
  EXPECT_EQ(move.position.turn, Side::kBlack);
}

TEST(GameRules, RejectsInvalidMoves) {
  const Position initial{InitialBoard()};
  EXPECT_TRUE(ValidateMove(initial, {-1, 0}, {4, 1}));
  EXPECT_TRUE(ValidateMove(initial, {5, 0}, {8, 1}));
  EXPECT_TRUE(ValidateMove(initial, {0, 1}, {1, 0}));
  EXPECT_TRUE(ValidateMove(initial, {5, 0}, {6, 1}));
  const Position invalid{"short"};
  EXPECT_TRUE(LegalMoves(invalid).empty());
  EXPECT_TRUE(ValidateMove(invalid, {5, 0}, {4, 1}));
}

TEST(GameRules, BlackMovesForward) {
  Position position{InitialBoard(), Side::kBlack};
  EXPECT_FALSE(ValidateMove(position, {2, 1}, {3, 0}));
  const auto isolated = PositionWith({{{3, 2}, 'b'}, {{0, 1}, 'w'}}, Side::kBlack);
  EXPECT_TRUE(ValidateMove(isolated, {3, 2}, {2, 1}));
  const auto move = ApplyMove(position, {2, 1}, {3, 0});
  EXPECT_EQ(move.position.board[CellIndex({3, 0})], 'b');
  EXPECT_EQ(move.position.turn, Side::kWhite);
}

TEST(GameRules, MandatoryCaptureAndChain) {
  const auto position = PositionWith({{{5, 0}, 'w'}, {{7, 6}, 'w'}, {{4, 1}, 'b'},
                                      {{2, 3}, 'b'}, {{0, 7}, 'b'}});
  MoveResult first;
  EXPECT_EQ(TryApplyMove(position, {7, 6}, {6, 5}, first), "capture is mandatory");
  ASSERT_FALSE(TryApplyMove(position, {5, 0}, {3, 2}, first));
  MoveResult rejected = first;
  EXPECT_EQ(TryApplyMove(first.position, {3, 2}, {2, 1}, rejected), "capture is mandatory");
  EXPECT_EQ(rejected.position.board, first.position.board);
  EXPECT_EQ(first.captured_cell, CellIndex({4, 1}));
  EXPECT_EQ(first.position.turn, Side::kWhite);
  EXPECT_EQ(first.position.capture_from, CellIndex({3, 2}));
  EXPECT_EQ(first.position.board[CellIndex({4, 1})], 'b');
  EXPECT_EQ(first.position.captured, std::vector<int>{CellIndex({4, 1})});
  EXPECT_TRUE(ValidateMove(first.position, {3, 2}, {5, 0}));
  const auto second = ApplyMove(first.position, {3, 2}, {1, 4});
  EXPECT_EQ(second.position.turn, Side::kBlack);
  EXPECT_EQ(second.position.capture_from, -1);
  EXPECT_TRUE(second.position.captured.empty());
  EXPECT_EQ(second.position.board[CellIndex({4, 1})], '.');
  EXPECT_EQ(second.position.board[CellIndex({2, 3})], '.');
}

TEST(GameRules, ChainRestrictsChoicesToTheSamePiece) {
  const auto position = PositionWith({{{5, 0}, 'w'}, {{4, 1}, 'b'}, {{2, 1}, 'b'},
                                      {{2, 3}, 'b'}, {{7, 6}, 'w'}, {{6, 5}, 'b'}});
  const Cell active{3, 2};
  ASSERT_FALSE(ValidateMove(position, {7, 6}, {5, 4}));
  const auto chain = ApplyMove(position, {5, 0}, active).position;
  EXPECT_EQ(ValidateMove(chain, {7, 6}, {5, 4}), "continue capturing with the same piece");

  const auto choices = LegalMoves(chain);
  ASSERT_EQ(choices.size(), 2u);
  EXPECT_EQ(std::ranges::count(choices, Cell{1, 0}, &Move::to), 1);
  EXPECT_EQ(std::ranges::count(choices, Cell{1, 4}, &Move::to), 1);
  for (const auto& move : choices) {
    EXPECT_EQ(move.from, active);
    const auto result = ApplyMove(chain, active, move.to);
    EXPECT_EQ(result.captured_cell, move.captured_cell);
    EXPECT_EQ(result.position.turn, Side::kBlack);
    EXPECT_EQ(result.position.board[CellIndex({6, 5})], 'b');
  }
}

TEST(GameRules, MenCaptureBackwards) {
  const auto white = PositionWith({{{3, 2}, 'w'}, {{4, 3}, 'b'}, {{0, 1}, 'b'}, {{5, 0}, 'w'}});
  EXPECT_EQ(ValidateMove(white, {5, 0}, {4, 1}), "capture is mandatory");
  const auto capture = ApplyMove(white, {3, 2}, {5, 4});
  EXPECT_EQ(capture.position.board[CellIndex({4, 3})], '.');
  EXPECT_EQ(capture.position.turn, Side::kBlack);
  const auto black = PositionWith({{{4, 3}, 'b'}, {{3, 2}, 'w'}, {{7, 0}, 'w'}},
                                  Side::kBlack);
  EXPECT_FALSE(ValidateMove(black, {4, 3}, {2, 1}));
}

TEST(GameRules, PlayerChoosesBetweenCaptureBranches) {
  const Cell from{5, 2};
  const Cell left{3, 0};
  const Cell right{3, 4};
  const auto position = PositionWith({{from, 'w'}, {{4, 1}, 'b'},
                                      {{4, 3}, 'b'}, {{2, 5}, 'b'}});
  const auto moves = LegalMoves(position);
  ASSERT_EQ(moves.size(), 2u);
  EXPECT_EQ(moves[0].from, from);
  EXPECT_EQ(moves[0].to, left);
  EXPECT_EQ(moves[0].captured_cell, CellIndex({4, 1}));
  EXPECT_EQ(moves[1].from, from);
  EXPECT_EQ(moves[1].to, right);
  EXPECT_EQ(moves[1].captured_cell, CellIndex({4, 3}));

  EXPECT_FALSE(ValidateMove(position, from, left));
  EXPECT_FALSE(ValidateMove(position, from, right));
  EXPECT_EQ(ApplyMove(position, from, left).position.turn, Side::kBlack);
  EXPECT_EQ(ApplyMove(position, from, right).position.turn, Side::kWhite);
}

TEST(GameRules, FlyingKingAndCapture) {
  auto position = PositionWith({{{5, 2}, 'W'}, {{0, 7}, 'b'}});
  const auto quiet = ApplyMove(position, {5, 2}, {2, 5});
  EXPECT_EQ(quiet.position.board[CellIndex({2, 5})], 'W');
  EXPECT_FALSE(ValidateMove(position, {5, 2}, {7, 4}));
  position.board[CellIndex({4, 3})] = 'w';
  EXPECT_TRUE(ValidateMove(position, {5, 2}, {2, 5}));
  const auto captures = PositionWith({{{7, 0}, 'W'}, {{5, 2}, 'b'}, {{3, 4}, 'b'}});
  EXPECT_TRUE(ValidateMove(captures, {7, 0}, {2, 5}));
  const auto first = ApplyMove(captures, {7, 0}, {4, 3});
  EXPECT_FALSE(ValidateMove(first.position, {4, 3}, {2, 5}));
  EXPECT_FALSE(ValidateMove(first.position, {4, 3}, {0, 7}));
}

TEST(GameRules, CapturedPiecesBlockKing) {
  const auto position = PositionWith({{{4, 3}, 'W'}, {{3, 4}, 'b'},
                                      {{1, 6}, 'b'}, {{5, 2}, 'b'}});
  const auto move = ApplyMove(position, {4, 3}, {2, 5});
  EXPECT_TRUE(ValidateMove(move.position, {2, 5}, {6, 1}));
  const auto last = ApplyMove(move.position, {2, 5}, {0, 7});
  EXPECT_EQ(last.position.board, PositionWith({{{0, 7}, 'W'}, {{5, 2}, 'b'}}).board);
  EXPECT_EQ(last.position.turn, Side::kBlack);
  EXPECT_FALSE(last.winner);
}

TEST(GameRules, PromotionAndVictory) {
  const auto position = PositionWith({{{2, 1}, 'w'}, {{1, 2}, 'b'}, {{3, 6}, 'b'}});
  const auto promoted = ApplyMove(position, {2, 1}, {0, 3});
  EXPECT_TRUE(promoted.promoted);
  EXPECT_EQ(promoted.position.board[CellIndex({0, 3})], 'W');
  EXPECT_EQ(promoted.position.turn, Side::kWhite);
  EXPECT_FALSE(promoted.winner);
  EXPECT_EQ(ValidateMove(promoted.position, {0, 3}, {1, 4}), "capture is mandatory");
  const auto last = ApplyMove(promoted.position, {0, 3}, {4, 7});
  EXPECT_FALSE(last.promoted);
  EXPECT_EQ(last.winner, Side::kWhite);
  EXPECT_TRUE(LegalMoves(last.position).empty());
}

TEST(GameRules, PromotedKingCanChooseWhereToLandAfterCapture) {
  const auto position = PositionWith({{{5, 0}, 'b'}, {{6, 1}, 'w'}, {{5, 4}, 'W'},
                                      {{3, 4}, 'w'}}, Side::kBlack);
  const auto king = ApplyMove(position, {5, 0}, {7, 2}).position;
  ASSERT_EQ(king.board[CellIndex({7, 2})], 'B');
  const auto choices = LegalMoves(king);
  ASSERT_EQ(choices.size(), 3u);
  for (Cell target : {Cell{4, 5}, Cell{3, 6}, Cell{2, 7}}) {
    EXPECT_EQ(std::ranges::count(choices, target, &Move::to), 1);
  }
  const auto near = ApplyMove(king, {7, 2}, {4, 5}).position;
  EXPECT_EQ(near.capture_from, CellIndex({4, 5}));
  EXPECT_FALSE(ValidateMove(near, {4, 5}, {2, 3}));
  const auto far = ApplyMove(king, {7, 2}, {2, 7}).position;
  EXPECT_EQ(far.turn, Side::kWhite);
  EXPECT_TRUE(far.captured.empty());
}

TEST(GameRules, BlackPromotion) {
  const auto position = PositionWith({{{6, 1}, 'b'}, {{4, 7}, 'w'}}, Side::kBlack);
  const auto move = ApplyMove(position, {6, 1}, {7, 0});
  EXPECT_TRUE(move.promoted);
  EXPECT_EQ(move.position.board[CellIndex({7, 0})], 'B');
  EXPECT_EQ(move.position.turn, Side::kWhite);
}

TEST(GameRules, QuietPromotionEndsTurn) {
  const auto position = PositionWith({{{1, 2}, 'w'}, {{3, 6}, 'b'}});
  const auto move = ApplyMove(position, {1, 2}, {0, 3});
  EXPECT_TRUE(move.promoted);
  EXPECT_EQ(move.position.board[CellIndex({0, 3})], 'W');
  EXPECT_EQ(move.position.turn, Side::kBlack);
  EXPECT_EQ(move.position.capture_from, -1);
}

TEST(GameRules, CaptureCanReturnToStartingCell) {
  auto position = PositionWith({{{6, 3}, 'W'}, {{5, 4}, 'b'}, {{3, 4}, 'b'},
                                {{3, 2}, 'b'}, {{5, 2}, 'b'}});
  position = ApplyMove(position, {6, 3}, {4, 5}).position;
  position = ApplyMove(position, {4, 5}, {2, 3}).position;
  position = ApplyMove(position, {2, 3}, {4, 1}).position;
  const auto move = ApplyMove(position, {4, 1}, {6, 3});
  EXPECT_EQ(move.position.board[CellIndex({6, 3})], 'W');
  ASSERT_TRUE(move.winner);
  EXPECT_EQ(*move.winner, Side::kWhite);
}

TEST(GameRules, VictoryWhenOpponentCannotMove) {
  const auto position = PositionWith({{{7, 0}, 'w'}, {{7, 2}, 'w'}, {{5, 0}, 'w'},
                                      {{5, 2}, 'w'}, {{4, 3}, 'w'}, {{5, 4}, 'w'},
                                      {{6, 1}, 'b'}});
  const auto move = ApplyMove(position, {5, 4}, {4, 5});
  ASSERT_TRUE(move.winner);
  EXPECT_EQ(*move.winner, Side::kWhite);
}

TEST(GameRules, ClearsCapturedPieces) {
  auto position = PositionWith({{{3, 2}, 'w'}, {{4, 1}, 'b'}, {{2, 3}, 'b'}});
  position.capture_from = CellIndex({3, 2});
  position.captured = {CellIndex({4, 1}), CellIndex({2, 3})};
  ClearCapturedPieces(position);
  EXPECT_EQ(position.board[CellIndex({4, 1})], '.');
  EXPECT_EQ(position.board[CellIndex({2, 3})], '.');
  EXPECT_TRUE(position.captured.empty());
  EXPECT_EQ(position.capture_from, -1);
}

TEST(GameRules, Sides) {
  EXPECT_EQ(ParseSide("white"), Side::kWhite);
  EXPECT_EQ(ParseSide("black"), Side::kBlack);
  EXPECT_FALSE(ParseSide("invalid"));
  EXPECT_EQ(SideName(Opponent(Side::kWhite)), "black");
  EXPECT_EQ(SideName(Opponent(Side::kBlack)), "white");
}
