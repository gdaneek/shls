#include "shls/game_api.h"

#include <drogon/orm/Exception.h>

namespace mini_checkers {

using drogon::Task;

Task<GameApi::Response> GameApi::ListBans(Request request) {
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kAdmin)) co_return denied;
  const auto& name = request->getParameter("username");
  const auto& status = request->getParameter("status");
  if ((request->parameters().contains("username") && !ValidUsername(name)) ||
      (request->parameters().contains("status") && status != "pending" && status != "temporary" &&
       status != "permanent" && status != "expired" && status != "lifted")) {
    co_return ErrorResponse(drogon::k400BadRequest, "invalid username or ban status");
  }

  try {
    const auto rows = co_await db_->execSqlCoro(R"sql(
        SELECT row_to_json(h) AS ban FROM ban_history h
        WHERE ($1::text = '' OR username = $1) AND ($2::text = '' OR status = $2)
        ORDER BY id DESC
        )sql", name, status);
    Json::Value history(Json::arrayValue);
    for (const auto& row : rows) history.append(ParseJson(row["ban"].as<std::string>()));
    auto response = JsonResponse(drogon::k200OK, history);
    response->addHeader("Cache-Control", "no-store");
    co_return response;
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
}

Task<GameApi::Response> GameApi::BanPlayer(Request request, std::string raw_game_id) {
  std::string actor;
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kModerate, &actor)) {
    co_return denied;
  }
  const auto id = NormalizeGameId(std::move(raw_game_id));
  if (!id) co_return GameNotFound();
  const auto json = request->getJsonObject();
  if (!json || !json->isObject() || json->size() != 2 ||
      !(*json)["side"].isString() || !ParseSide((*json)["side"].asString()) ||
      !(*json)["reason"].isString() || !ValidMessageText((*json)["reason"].asString())) {
    co_return ErrorResponse(drogon::k400BadRequest, "expected a side and a public reason");
  }

  try {
    const auto rows = co_await db_->execSqlCoro(R"sql(
        SELECT issue_ban($1, p.username, g.id, $4, $5) AS ban
        FROM games g LEFT JOIN game_players p ON p.game_id = g.id AND p.side = $3
        WHERE g.id = $2::uuid
        )sql", actor, *id, (*json)["side"].asString(), (*json)["reason"].asString(), RequestId(request));
    if (rows.empty()) co_return GameNotFound();
    co_return co_await BanResponse(ParseJson(rows[0]["ban"].as<std::string>()));
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
}

Task<GameApi::Response> GameApi::BanResponse(Json::Value ban) {
  if (ban.isMember("error")) {
    if (ban["error"] == "forbidden") {
      co_return ErrorResponse(drogon::k403Forbidden, "insufficient access role");
    }
    co_return ErrorResponse(drogon::k409Conflict, "game or player unavailable for a ban");
  }
  for (const auto& game : ban["closed"]) {
    const auto id = game.asString();
    co_await InvalidateCache(id);
  }
  ban.removeMember("closed");
  co_return JsonResponse(drogon::k201Created, ban);
}

}  // namespace mini_checkers
