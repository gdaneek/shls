#include <drogon/HttpClient.h>
#include <drogon/orm/DbClient.h>
#include <drogon/utils/Utilities.h>
#include <gtest/gtest.h>
#include <trantor/net/EventLoopThread.h>

#include <cstdlib>
#include <stdexcept>
#include <string>

namespace {

using namespace drogon;

class GameHttp : public testing::Test {
 protected:
  void SetUp() override {
    const char* database = std::getenv("PGDATABASE");
    ASSERT_TRUE(database && std::string(database) == "mini_checkers_test")
        << "Use a disposable mini_checkers_test database";
    db = orm::DbClient::newPgClient("dbname=mini_checkers_test connect_timeout=3", 1);
    db->setTimeout(5);
    loop.run();
    client = HttpClient::newHttpClient("127.0.0.1", 8000, false, loop.getLoop());
    admin = utils::getSha256(utils::getUuid());
    db->execSqlSync("INSERT INTO app_users(username, role, token_hash) "
                    "VALUES (lower($1), 'admin', lower($2))",
                    "admin_" + admin.substr(0, 8), utils::getSha256(admin));
  }

  Json::Value Call(HttpMethod method, const std::string& path, int expected,
                   const std::string& key = {}, const std::string& body = {},
                   const std::string& side = {}) {
    auto request = HttpRequest::newHttpRequest();
    request->setMethod(method);
    request->setPath(path);
    if (!key.empty()) request->addHeader("Authorization", "Bearer " + key);
    if (!side.empty()) request->addHeader("X-Player-Token", side);
    if (!body.empty()) {
      request->setContentTypeCode(CT_APPLICATION_JSON);
      request->setBody(body);
    }
    const auto [result, response] = client->sendRequest(request, 5);
    if (result != ReqResult::Ok || !response || !response->getJsonObject()) {
      throw std::runtime_error("No JSON response for " + path);
    }
    EXPECT_EQ(response->statusCode(), expected) << path;
    return *response->getJsonObject();
  }

  std::string Register(const std::string& name, const std::string& role) {
    Json::Value user;
    user["username"] = name;
    user["role"] = role;
    return Call(Post, "/users", 201, admin, user.toStyledString())["access_token"].asString();
  }

  trantor::EventLoopThread loop;
  HttpClientPtr client;
  orm::DbClientPtr db;
  std::string admin;
};

TEST_F(GameHttp, DatabaseRoleCannotManageSchemaOrDeleteGames) {
  const auto rows = db->execSqlSync(R"sql(
    SELECT current_user = 'mini_checkers_api' AND NOT rolsuper
           AND NOT rolcreaterole AND NOT rolcreatedb AS restricted,
           has_schema_privilege('public', 'CREATE') AS can_create,
           has_table_privilege('games', 'DELETE') AS delete_games,
           has_table_privilege('app_users', 'DELETE') AS delete_users,
           has_table_privilege('outbox_events', 'DELETE') AS delete_events,
           has_table_privilege('outbox_events', 'UPDATE') AS update_events,
           has_function_privilege('pg_try_advisory_xact_lock(bigint)', 'EXECUTE') AS can_lock,
           EXISTS (SELECT FROM pg_stat_activity WHERE datname = current_database()
                   AND application_name = 'game-api' AND usename = current_user) AS api_connected
    FROM pg_roles WHERE rolname = current_user)sql");
  ASSERT_EQ(rows.size(), 1u);
  EXPECT_TRUE(rows[0]["restricted"].as<bool>());
  EXPECT_FALSE(rows[0]["can_create"].as<bool>());
  EXPECT_FALSE(rows[0]["delete_games"].as<bool>());
  EXPECT_FALSE(rows[0]["delete_users"].as<bool>());
  EXPECT_TRUE(rows[0]["delete_events"].as<bool>());
  EXPECT_FALSE(rows[0]["update_events"].as<bool>());
  EXPECT_TRUE(rows[0]["can_lock"].as<bool>());
  EXPECT_TRUE(rows[0]["api_connected"].as<bool>());
}

TEST_F(GameHttp, AccessFollowsRoleChanges) {
  Call(Get, "/me", 401);
  Call(Get, "/me", 401, std::string(64, 'z'));
  Call(Post, "/users", 400, admin, R"({"username":"Invalid","role":"player"})");
  Call(Post, "/users", 400, admin, R"({"username":"guest","role":"viewer"})");
  const auto key = Register("clerk", "registrar");
  Call(Post, "/games", 403, key);
  Call(Post, "/users", 403, key, R"({"username":"other","role":"admin"})");
  Call(Post, "/users", 201, key, R"({"username":"guest","role":"player"})");
  Call(Patch, "/users/clerk", 200, admin, R"({"role":"moderator"})");
  EXPECT_EQ(Call(Get, "/me", 200, key)["role"], "moderator");
  Call(Post, "/users", 403, key, R"({"username":"another","role":"player"})");
  const auto users = Call(Get, "/users", 200, admin);
  ASSERT_GE(users.size(), 3u);
  for (const auto& user : users) {
    EXPECT_FALSE(user.isMember("token_hash") || user.isMember("access_token"));
  }
}

TEST_F(GameHttp, OnlyCommittedMovesReachHistoryAndOutbox) {
  Call(Get, "/games/not-a-uuid", 404);
  const auto white = Register("alice", "player");
  const auto black = Register("bob", "player");
  const auto created = Call(Post, "/games", 201, white);
  const auto id = created["game_id"].asString();
  const auto path = "/games/" + id;
  const auto token = created["player_token"].asString();
  const auto joined = Call(Post, path + "/join", 200, black);
  const auto move = R"({"from":[5,0],"to":[4,1]})";
  Call(Post, path + "/moves", 403, black, move, token);
  Call(Post, path + "/moves", 200, white, move, token);
  Call(Post, path + "/moves", 409, white, move, token);
  Call(Post, path + "/messages", 201, white, R"({"text":"Ход за чёрными"})", token);
  const auto state = Call(Get, path, 200);
  EXPECT_EQ(state["version"], 3);
  EXPECT_EQ(state["board"][4], ".w......");
  EXPECT_EQ(state["current_turn"], "black");
  EXPECT_EQ(state["messages"][0]["username"], "alice");
  const auto moves = Call(Get, path + "/moves", 200)["moves"];
  ASSERT_EQ(moves.size(), 1u);
  EXPECT_EQ(moves, state["recent_moves"]);
  const auto final = Call(Post, path + "/finish", 200, black, {},
                          joined["player_token"].asString());
  EXPECT_EQ(final["winner"], "white");
  const auto leaders = Call(Get, "/leaderboard", 200);
  ASSERT_FALSE(leaders.empty());
  EXPECT_EQ(leaders[0]["username"], "alice");
  const auto rows = db->execSqlSync(
      "SELECT string_agg(type, ',' ORDER BY sequence) AS events "
      "FROM outbox_events WHERE game_id = $1::uuid", id);
  EXPECT_EQ(rows[0]["events"].as<std::string>(), "game.created,player.joined,move.made,game.finished");
}

TEST_F(GameHttp, WinningMovePrecedesResultInOutbox) {
  const auto white = Register("victor", "player");
  const auto created = Call(Post, "/games", 201, white);
  const auto id = created["game_id"].asString();
  const auto path = "/games/" + id;
  Call(Post, path + "/join", 200, Register("rival", "player"));

  // Capturing the last black piece emits both events in one SQL statement.
  std::string board(64, '.');
  board[5 * 8] = 'w';
  board[4 * 8 + 1] = 'b';
  db->execSqlSync("UPDATE games SET board = $1 WHERE id = $2::uuid", board, id);
  const auto final = Call(Post, path + "/moves", 200, white,
                          R"({"from":[5,0],"to":[3,2]})", created["player_token"].asString());
  ASSERT_EQ(final["winner"], "white");
  const auto events = db->execSqlSync(
      "SELECT type, request_id FROM outbox_events WHERE game_id = $1::uuid "
      "AND type IN ('move.made', 'game.finished') ORDER BY sequence", id);
  ASSERT_EQ(events.size(), 2u);
  EXPECT_EQ(events[0]["type"].as<std::string>(), "move.made");
  EXPECT_EQ(events[1]["type"].as<std::string>(), "game.finished");
  EXPECT_EQ(events[0]["request_id"].as<std::string>(), events[1]["request_id"].as<std::string>());
}

TEST_F(GameHttp, LiftingBanRestoresAccessButKeepsTheForfeit) {
  const auto judge = Register("judge", "moderator");
  const auto player = Register("carol", "player");
  const auto opponent = Register("dave", "player");
  const auto path = "/games/" + Call(Post, "/games", 201, player)["game_id"].asString();
  Call(Post, path + "/join", 200, opponent);
  const auto ban = Call(Post, path + "/ban", 201, judge, R"({"side":"white","reason":"abuse"})");
  const auto review = "/bans/" + ban["id"].asString();
  Call(Post, "/games", 403, player);
  Call(Patch, review, 403, judge, R"({"decision":"lift"})");
  Call(Patch, review, 400, admin,
       R"({"decision":"temporary","expires_at":"2099-02-31T00:00:00Z"})");
  const auto decision = Call(Patch, review, 200, admin,
                             R"({"decision":"temporary","expires_at":"2099-03-01T00:00:00Z"})");
  EXPECT_EQ(decision["status"], "temporary");
  Call(Patch, review, 200, admin, R"({"decision":"lift","comment":"private"})");
  Call(Post, "/games", 201, player);
  const auto state = Call(Get, path, 200);
  EXPECT_EQ(state["winner"], "black");
  EXPECT_EQ(state["finish_reason"], "ban");
  const auto messages = Call(Get, path + "/messages", 200)["messages"];
  ASSERT_EQ(messages.size(), 1u);
  EXPECT_NE(messages[0]["text"].asString().find("abuse"), std::string::npos);
  EXPECT_EQ(messages.toStyledString().find("private"), std::string::npos);
}

}  // namespace
