#include "shls/game_api.h"

#include <drogon/orm/Exception.h>

#include <charconv>
#include <utility>

namespace mini_checkers {
namespace {

// Serialize the insert with moves and game closure. Neither author nor message
// type comes from the request body. Old sides without an account cannot write.
constexpr char kPostMessage[] = R"sql(
    WITH game AS (
      SELECT id, status FROM games WHERE id = $1::uuid FOR UPDATE
    ), author AS (
      SELECT username FROM game_players
      WHERE game_id = $1::uuid AND username = $2 AND token_hash = $3
    ), posted AS (
      INSERT INTO game_messages (game_id, username, text)
      SELECT game.id, author.username, $4 FROM game CROSS JOIN author
      WHERE game.status <> 'finished'
      RETURNING id, username, type, text, created_at
    )
    SELECT game.status, EXISTS (SELECT FROM author) AS participant,
           (SELECT row_to_json(posted) FROM posted) AS message
    FROM game)sql";

}  // namespace

drogon::Task<GameApi::Response> GameApi::PostMessage(Request request, std::string raw_game_id) {
  std::string username;
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kPlay, &username)) {
    co_return denied;
  }
  const auto game_id = NormalizeGameId(std::move(raw_game_id));
  if (!game_id) co_return GameNotFound();
  const auto token = request->getHeader("x-player-token");
  if (token.empty()) {
    co_return ErrorResponse(drogon::k401Unauthorized, "the X-Player-Token header is required");
  }
  const auto json = request->getJsonObject();
  if (!json || !json->isObject() || json->size() != 1 || !(*json)["text"].isString() ||
      !ValidMessageText((*json)["text"].asString())) {
    co_return ErrorResponse(drogon::k400BadRequest, "expected a message of 1 to 300 characters");
  }

  try {
    auto rows = co_await db_->execSqlCoro(kPostMessage, *game_id, username, HashToken(token),
                                          (*json)["text"].asString());
    if (rows.empty()) co_return GameNotFound();
    if (!rows[0]["participant"].as<bool>()) {
      co_return ErrorResponse(drogon::k403Forbidden, "invalid player token");
    }
    if (rows[0]["status"].as<std::string>() == "finished") {
      co_return ErrorResponse(drogon::k409Conflict, "the game is already finished");
    }
    co_await InvalidateCache(*game_id);
    co_return JsonResponse(drogon::k201Created, ParseJson(rows[0]["message"].as<std::string>()));
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
}

drogon::Task<> GameApi::AttachChat(Json::Value& state) {
  // A failed history lookup must not hide a committed move or a new side token.
  try {
    const auto game_id = state["game_id"].asString();
    if (co_await LoadMessages(game_id, state)) co_return;
  } catch (const drogon::orm::DrogonDbException& error) {
    LOG_WARN << "chat history unavailable after game update: " << error.base().what();
  }
  state["messages"] = Json::Value(Json::arrayValue);
  state["has_older"] = false;
}

drogon::Task<GameApi::Response> GameApi::GetMessages(Request request, std::string raw_game_id) {
  const auto game_id = NormalizeGameId(std::move(raw_game_id));
  if (!game_id) co_return GameNotFound();
  std::int64_t before = 0;
  if (request->parameters().contains("before")) {
    const auto& value = request->getParameter("before");
    const auto end = value.data() + value.size();
    const auto parsed = std::from_chars(value.data(), end, before);
    if (parsed.ec != std::errc{} || parsed.ptr != end || before <= 0) {
      co_return ErrorResponse(drogon::k400BadRequest, "invalid message cursor");
    }
  }
  try {
    Json::Value body;
    if (!co_await LoadMessages(*game_id, body, before)) co_return GameNotFound();
    co_return JsonResponse(drogon::k200OK, body);
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
}

}  // namespace mini_checkers
