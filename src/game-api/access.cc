#include "shls/game_api.h"

#include <drogon/orm/Exception.h>
#include <drogon/utils/Utilities.h>
#include <strings.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <stdexcept>
#include <utility>

namespace mini_checkers {

bool GameApi::ValidUsername(const std::string& name) {
  if (name.empty() || name.size() > 32 || name[0] < 'a' || name[0] > 'z') return false;
  return std::all_of(name.begin(), name.end(), [](char c) {
    return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-' || c == '_';
  });
}

namespace {

bool ValidRole(const Json::Value& role) {
  if (!role.isString()) return false;
  const std::string value = role.asString();
  return value == "player" || value == "registrar" || value == "moderator" || value == "admin";
}

}  // namespace

using drogon::Task;

std::string GameApi::NewToken() {
  std::array<unsigned char, 32> bytes{};
  if (!drogon::utils::secureRandomBytes(bytes.data(), bytes.size())) {
    throw std::runtime_error("secure random generator is unavailable");
  }
  static constexpr char kHex[] = "0123456789abcdef";
  std::string token;
  for (unsigned char byte : bytes) {
    token += kHex[byte >> 4];
    token += kHex[byte & 0x0f];
  }
  return token;
}

std::string GameApi::HashToken(const std::string& token) {
  return drogon::utils::getSha256(token);
}

std::string GameApi::BearerHash(const Request& request) {
  const auto& header = request->getHeader("authorization");
  if (strncasecmp(header.c_str(), "Bearer ", 7) != 0) return {};
  const auto first = header.find_first_not_of(' ', 7);
  if (first == std::string::npos || header.size() - first != 64) return {};
  const auto token = header.substr(first);
  if (!std::all_of(token.begin(), token.end(), [](unsigned char c) { return std::isxdigit(c); })) {
    return {};
  }
  return HashToken(token);
}

GameApi::Response GameApi::BearerRequired() {
  auto response = ErrorResponse(drogon::k401Unauthorized, "a valid bearer access token is required");
  response->addHeader("WWW-Authenticate", "Bearer realm=\"mini-checkers\"");
  return response;
}

Task<GameApi::Response> GameApi::Authenticate(const std::string& token_hash, Account& account) {
  if (token_hash.empty()) co_return BearerRequired();
  try {
    auto users = co_await db_->execSqlCoro(
        "SELECT username, role, is_banned(username) AS banned "
        "FROM app_users WHERE token_hash = lower($1)", token_hash);
    if (users.empty()) co_return BearerRequired();
    account.username = users[0]["username"].as<std::string>();
    if (!users[0]["role"].isNull()) account.role = users[0]["role"].as<std::string>();
    account.banned = users[0]["banned"].as<bool>();
    co_return nullptr;
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
}

Task<GameApi::Response> GameApi::CheckAccess(std::string token_hash, Access access,
                                            std::string* username) {
  Account account;
  if (auto error = co_await Authenticate(token_hash, account)) co_return error;
  if (account.banned) co_return ErrorResponse(drogon::k403Forbidden, "account is banned");
  const auto& role = account.role;
  const bool allowed = (access == Access::kPlay && role == "player") ||
                       (access == Access::kRegister && (role == "registrar" || role == "admin")) ||
                       (access == Access::kModerate && (role == "moderator" || role == "admin")) ||
                       (access == Access::kAdmin && role == "admin");
  if (!allowed) co_return ErrorResponse(drogon::k403Forbidden, "insufficient access role");
  if (username) *username = account.username;
  co_return nullptr;
}

Task<GameApi::Response> GameApi::ListUsers(Request request) {
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kAdmin)) co_return denied;
  try {
    const auto rows = co_await db_->execSqlCoro(
        "SELECT username, role, is_banned(username) AS banned "
        "FROM app_users ORDER BY username COLLATE \"C\"");
    Json::Value users(Json::arrayValue);
    for (const auto& row : rows) {
      Json::Value user;
      user["username"] = row["username"].as<std::string>();
      user["role"] = row["role"].isNull() ? Json::Value() : Json::Value(row["role"].as<std::string>());
      user["banned"] = row["banned"].as<bool>();
      users.append(std::move(user));
    }
    co_return JsonResponse(drogon::k200OK, users);
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
}

Task<GameApi::Response> GameApi::CreateUser(Request request) {
  const auto actor_hash = BearerHash(request);
  if (auto denied = co_await CheckAccess(actor_hash, Access::kRegister)) co_return denied;
  const auto json = request->getJsonObject();
  if (!json || !json->isObject() || !(*json)["username"].isString() ||
      !ValidUsername((*json)["username"].asString()) || !ValidRole((*json)["role"])) {
    co_return ErrorResponse(drogon::k400BadRequest, "expected a valid username and role");
  }
  const auto username = (*json)["username"].asString();
  const auto role = (*json)["role"].asString();
  const auto token = NewToken();
  try {
    // A concurrent role change must finish before the insert or wait for it.
    auto result = co_await db_->execSqlCoro(R"sql(
        WITH actor AS (
          SELECT username FROM app_users WHERE token_hash = lower($1)
            AND (role = 'admin' OR (role = 'registrar' AND $3 = 'player')) FOR SHARE
        ), created AS (
          INSERT INTO app_users (username, role, token_hash)
          SELECT $2, $3, lower($4) FROM actor
          ON CONFLICT (username) DO NOTHING RETURNING username
        )
        SELECT EXISTS (SELECT FROM actor) AS allowed, EXISTS (SELECT FROM created) AS created
        )sql", actor_hash, username, role, HashToken(token));
    if (!result[0]["allowed"].as<bool>()) {
      co_return ErrorResponse(drogon::k403Forbidden, "insufficient access role");
    }
    if (!result[0]["created"].as<bool>()) {
      co_return ErrorResponse(drogon::k409Conflict, "username already exists");
    }
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
  Json::Value body;
  body["username"] = username;
  body["role"] = role;
  body["access_token"] = token;
  auto response = JsonResponse(drogon::k201Created, body);
  response->addHeader("Cache-Control", "no-store");
  co_return response;
}

Task<GameApi::Response> GameApi::ChangeRole(Request request, std::string username) {
  const auto actor_hash = BearerHash(request);
  if (auto denied = co_await CheckAccess(actor_hash, Access::kAdmin)) co_return denied;
  const auto json = request->getJsonObject();
  if (!ValidUsername(username) || !json || !json->isObject() || !ValidRole((*json)["role"])) {
    co_return ErrorResponse(drogon::k400BadRequest, "expected a valid username and role");
  }
  const auto role = (*json)["role"].asString();
  try {
    // Lock both accounts in username order, including when A demotes B while B demotes A.
    auto result = co_await db_->execSqlCoro(R"sql(
        WITH accounts AS MATERIALIZED (
          SELECT username, role, token_hash FROM app_users
          WHERE token_hash = lower($1) OR username = $2 ORDER BY username FOR NO KEY UPDATE
        ), actor AS (
          SELECT username, role FROM accounts WHERE token_hash = lower($1)
        ), changed AS (
          UPDATE app_users AS u SET role = $3 FROM actor
          WHERE u.username = $2 AND actor.role = 'admin'
            AND (actor.username <> $2 OR $3 = 'admin')
            AND EXISTS (SELECT FROM accounts WHERE username = $2)
            AND (u.role = $3 OR NOT has_open_game(u.username))
            AND NOT is_banned(u.username)
          RETURNING u.username
        )
        SELECT EXISTS (SELECT FROM changed) AS changed,
               EXISTS (SELECT FROM accounts WHERE username = $2) AS found,
               (SELECT role FROM actor) AS role, (SELECT username FROM actor) AS actor
        )sql", actor_hash, username, role);
    if (result[0]["role"].as<std::string>() != "admin") {
      co_return ErrorResponse(drogon::k403Forbidden, "insufficient access role");
    }
    if (!result[0]["found"].as<bool>()) {
      co_return ErrorResponse(drogon::k404NotFound, "user not found");
    }
    if (!result[0]["changed"].as<bool>()) {
      const bool self = result[0]["actor"].as<std::string>() == username;
      co_return ErrorResponse(drogon::k409Conflict, self
          ? "an administrator cannot demote their own account" : "the player has an open game or ban");
    }
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
  Json::Value body;
  body["username"] = username;
  body["role"] = role;
  co_return JsonResponse(drogon::k200OK, body);
}

}  // namespace mini_checkers
