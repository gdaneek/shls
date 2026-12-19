#include <gtest/gtest.h>

#include <stdexcept>
#include <string>

#include "shls/game_state.h"

using namespace mini_checkers;

TEST(GameState, RejectsInvalidCoordinatesAndCorruptJson) {
  for (const auto* value : {"null", "{}", "[3]", "[1,2,3]", R"(["5",0])",
                            "[true,2]", "[1,0.5]", "[0,2147483648]"}) {
    EXPECT_FALSE(ParseCell(ParseJson(value))) << value;
  }
  EXPECT_THROW(ParseJson(R"({"board":)"), std::runtime_error);
  EXPECT_EQ(ParseCell(CellJson(40)), (Cell{5, 0}));
  EXPECT_TRUE(CellJson(-1).isNull());
}

TEST(GameState, PlayerTokenStaysOutsideThePublicSnapshot) {
  GameState game{.id = "game", .status = "waiting", .position = {InitialBoard()},
                 .version = 1, .white_username = "alice"};
  const auto reply = PlayerJoined(game, Side::kWhite, "private-token");
  EXPECT_EQ(reply["player_token"], "private-token");
  EXPECT_EQ(reply["side"], "white");
  const auto& snapshot = reply["game"];
  EXPECT_EQ(snapshot, ToJson(game));
  EXPECT_EQ(Serialize(snapshot).find("private-token"), std::string::npos);
  EXPECT_EQ(snapshot["players"], ParseJson(R"({"white":"alice","black":null})"));
  EXPECT_TRUE(snapshot["legal_moves"].isArray());
  EXPECT_TRUE(snapshot["legal_moves"].empty());
  EXPECT_TRUE(snapshot["winner"].isNull());
  EXPECT_FALSE(snapshot.isMember("finish_reason"));
}

TEST(GameState, ActiveSnapshotHasPlayableMovesForTheCurrentSide) {
  const GameState game{.status = "active", .position = {InitialBoard(), Side::kBlack},
                       .version = 3, .white_username = "alice", .black_username = "bob"};
  const auto state = ParseJson(Serialize(ToJson(game)));
  EXPECT_EQ(state["version"], 3);
  EXPECT_EQ(state["rules_version"], kRulesVersion);
  EXPECT_EQ(state["players"]["black"], "bob");
  EXPECT_EQ(state["current_turn"], "black");
  ASSERT_EQ(state["board"].size(), 8u);
  EXPECT_EQ(state["board"][2], ".b.b.b.b");
  ASSERT_EQ(state["legal_moves"].size(), 7u);
  for (const auto& move : state["legal_moves"]) {
    const auto from = ParseCell(move["from"]);
    const auto to = ParseCell(move["to"]);
    ASSERT_TRUE(from && to);
    EXPECT_FALSE(ValidateMove(game.position, *from, *to));
    EXPECT_TRUE(move.isMember("capture") && move["capture"].isNull());
  }
}

TEST(GameState, SnapshotPreservesPromotionAndForcedContinuation) {
  Position start{std::string(64, '.')};
  start.board[CellIndex({2, 1})] = 'w';
  start.board[CellIndex({1, 2})] = 'b';
  start.board[CellIndex({3, 6})] = 'b';
  const auto first = ApplyMove(start, {2, 1}, {0, 3});
  const auto state = ToJson({.status = "active", .position = first.position});
  EXPECT_EQ(state["board"][0], "...W....");
  EXPECT_EQ(state["board"][1], "..b.....");
  EXPECT_EQ(state["capture_from"], ParseJson("[0,3]"));
  EXPECT_EQ(state["captured_cells"], ParseJson("[[1,2]]"));
  EXPECT_EQ(state["legal_moves"], ParseJson(
      R"([{"from":[0,3],"to":[4,7],"capture":[3,6]}])"));
}

TEST(GameState, ForfeitHidesMovesEvenWhenTheBoardIsPlayable) {
  const GameState game{.status = "finished", .position = {InitialBoard()},
                       .winner = "black", .finish_reason = "ban"};
  const auto state = ToJson(game);
  EXPECT_EQ(state["finish_reason"], "ban");
  EXPECT_EQ(state["winner"], "black");
  EXPECT_TRUE(state["legal_moves"].isArray());
  EXPECT_TRUE(state["legal_moves"].empty());
}
