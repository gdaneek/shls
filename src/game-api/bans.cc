#include "shls/game_api.h"

#include <drogon/orm/Exception.h>

#include <charconv>
#include <ctime>

namespace mini_checkers {
namespace {

bool ValidDeadline(const Json::Value& body) {
  if (body["decision"] != "temporary") return !body.isMember("expires_at");
  if (!body["expires_at"].isString()) return false;
  const auto date = body["expires_at"].asString();
  constexpr auto format = "%Y-%m-%dT%H:%M:%SZ";
  std::tm parts{};
  if (date.size() != 20 || !strptime(date.c_str(), format, &parts)) return false;
  // Round-trip in UTC to catch impossible dates such as 31 February.
  timegm(&parts);
  char normalized[21];
  return std::strftime(normalized, sizeof(normalized), format, &parts) == date.size() &&
         date == normalized && parts.tm_year >= 70;
}

bool ValidReview(const Json::Value& body) {
  if (!body.isObject()) return false;
  const auto& decision = body["decision"];
  if (decision != "temporary" && decision != "permanent" && decision != "lift") return false;
  if (body.isMember("comment") &&
      (!body["comment"].isString() || !ValidMessageText(body["comment"].asString()))) return false;
  return ValidDeadline(body) &&
         body.size() == 1u + body.isMember("comment") + body.isMember("expires_at");
}

}  // namespace

using drogon::Task;

Task<GameApi::Response> GameApi::ReviewBan(Request request, std::string id) {
  std::string actor;
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kAdmin, &actor)) co_return denied;
  std::int64_t number = 0;
  const auto end = id.data() + id.size();
  const auto parsed = std::from_chars(id.data(), end, number);
  if (parsed.ec != std::errc{} || parsed.ptr != end || number <= 0) {
    co_return ErrorResponse(drogon::k404NotFound, "ban not found");
  }
  const auto json = request->getJsonObject();
  if (!json || !ValidReview(*json)) {
    co_return ErrorResponse(drogon::k400BadRequest, "invalid ban decision");
  }
  try {
    const auto rows = co_await db_->execSqlCoro(R"sql(
        SELECT review_ban($1, $2, $3, NULLIF($4, '')::timestamptz, NULLIF($5, '')) AS ban
        )sql", actor, number, (*json)["decision"].asString(),
        json->get("expires_at", "").asString(), json->get("comment", "").asString());
    co_return co_await BanResponse(ParseJson(rows[0]["ban"].as<std::string>()));
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
}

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

Task<GameApi::Response> GameApi::CreateBan(Request request) {
  std::string actor;
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kAdmin, &actor)) co_return denied;
  const auto json = request->getJsonObject();
  if (!json || !json->isObject() || json->size() != 3u + json->isMember("expires_at") ||
      !(*json)["username"].isString() || !ValidUsername((*json)["username"].asString()) ||
      !(*json)["reason"].isString() || !ValidMessageText((*json)["reason"].asString()) ||
      ((*json)["decision"] != "temporary" && (*json)["decision"] != "permanent") ||
      !ValidDeadline(*json)) {
    co_return ErrorResponse(drogon::k400BadRequest, "expected a player, public reason and ban duration");
  }
  try {
    const auto rows = co_await db_->execSqlCoro(R"sql(
        SELECT issue_ban($1, $2, NULL, $3, $4, NULLIF($5, '')::timestamptz) AS ban
        )sql", actor, (*json)["username"].asString(), (*json)["reason"].asString(),
        RequestId(request), json->get("expires_at", "").asString());
    co_return co_await BanResponse(ParseJson(rows[0]["ban"].as<std::string>()));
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
    if (ban["error"] == "deadline") {
      co_return ErrorResponse(drogon::k400BadRequest, "expected a future deadline");
    }
    if (ban["error"] == "not_found") {
      co_return ErrorResponse(drogon::k404NotFound, "ban not found");
    }
    if (ban["error"] == "closed") {
      co_return ErrorResponse(drogon::k409Conflict, "ban already reviewed or inactive");
    }
    co_return ErrorResponse(drogon::k409Conflict, "game or player unavailable for a ban");
  }
  const bool created = ban.isMember("closed");
  if (created) {
    for (const auto& game : ban["closed"]) {
      const auto id = game.asString();
      co_await InvalidateCache(id);
    }
    ban.removeMember("closed");
  }
  auto response = JsonResponse(created ? drogon::k201Created : drogon::k200OK, ban);
  response->addHeader("Cache-Control", "no-store");
  co_return response;
}

}  // namespace mini_checkers
