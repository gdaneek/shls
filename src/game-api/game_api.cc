#include "shls/game_api.h"

#include <drogon/HttpAppFramework.h>
#include <drogon/orm/Exception.h>
#include <drogon/utils/Utilities.h>
#include <json/json.h>
#include <trantor/net/EventLoop.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <exception>
#include <sstream>
#include <utility>

namespace mini_checkers {
namespace {

using drogon::HttpStatusCode;
using drogon::Task;

// Only the reader that reserved this miss may fill the cache. A concurrent
// move, message or ban deletes its marker along with any older game snapshot.
constexpr char kFillCache[] = R"lua(
  if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
  end
  return 0
)lua";

std::string CacheKey(const std::string& game_id) { return "game:" + game_id; }

}  // namespace

std::string GameApi::RequestId(const Request& request) {
  const std::string& header = request->getHeader("x-request-id");
  const bool valid = !header.empty() && header.size() <= 64 &&
                     std::all_of(header.begin(), header.end(), [](char c) {
                       return std::isalnum(static_cast<unsigned char>(c)) ||
                              c == '-';
                     });
  return valid ? header : drogon::utils::getUuid();
}

// Game ids are UUIDs; they are normalized to lower case so that the cache key
// is the same for every spelling of the id.
std::optional<std::string> GameApi::NormalizeGameId(std::string id) {
  if (id.size() != 36) return std::nullopt;
  for (std::size_t i = 0; i < id.size(); ++i) {
    const bool dash_position = i == 8 || i == 13 || i == 18 || i == 23;
    if (dash_position ? id[i] != '-'
                      : !std::isxdigit(static_cast<unsigned char>(id[i]))) {
      return std::nullopt;
    }
    id[i] = static_cast<char>(std::tolower(static_cast<unsigned char>(id[i])));
  }
  return id;
}

GameApi::Response GameApi::JsonResponse(HttpStatusCode code, const Json::Value& body) {
  auto response = drogon::HttpResponse::newHttpJsonResponse(body);
  response->setStatusCode(code);
  return response;
}

GameApi::Response GameApi::ErrorResponse(HttpStatusCode code, std::string_view message) {
  Json::Value body;
  body["error"] = std::string(message);
  return JsonResponse(code, body);
}

GameApi::Response GameApi::GameNotFound() {
  return ErrorResponse(drogon::k404NotFound, "game not found");
}

GameApi::Response GameApi::GameChanged() {
  return ErrorResponse(drogon::k409Conflict,
                       "the game was changed by another request, read it again and retry");
}

GameApi::Response GameApi::ServiceUnavailable(const std::string& reason) {
  LOG_ERROR << "database error: " << reason;
  return ErrorResponse(drogon::k503ServiceUnavailable,
                       "storage is temporarily unavailable");
}

GameApi::GameApi(drogon::orm::DbClientPtr db,
                 drogon::nosql::RedisClientPtr redis,
                 int cache_ttl_seconds)
    : db_(std::move(db)),
      redis_(std::move(redis)),
      cache_ttl_seconds_(cache_ttl_seconds) {}

void GameApi::RegisterRoutes() {
  auto& app = drogon::app();
  app.registerHandler(
      "/leaderboard",
      [this](Request) -> Task<Response> {
        try {
          const auto leaders = co_await LoadLeaderboard();
          co_return JsonResponse(drogon::k200OK, leaders);
        } catch (const drogon::orm::DrogonDbException& error) {
          co_return ServiceUnavailable(error.base().what());
        }
      },
      {drogon::Get});
  app.registerHandler(
      "/me",
      [this](Request request) -> Task<Response> {
        Account account;
        auto response = co_await Authenticate(BearerHash(request), account);
        if (!response) {
          Json::Value body;
          body["username"] = account.username;
          body["role"] = account.role ? Json::Value(*account.role) : Json::Value();
          body["banned"] = account.banned;
          response = JsonResponse(drogon::k200OK, body);
        }
        response->addHeader("Cache-Control", "no-store");
        co_return response;
      },
      {drogon::Get});
  app.registerHandler(
      "/users",
      [this](Request request) -> Task<Response> {
        auto response = co_await ListUsers(std::move(request));
        response->addHeader("Cache-Control", "no-store");
        co_return response;
      },
      {drogon::Get});
  app.registerHandler(
      "/users",
      [this](Request request) -> Task<Response> {
        co_return co_await CreateUser(std::move(request));
      },
      {drogon::Post});
  app.registerHandler(
      "/users/{username}",
      [this](Request request, std::string username) -> Task<Response> {
        co_return co_await ChangeRole(std::move(request), std::move(username));
      },
      {drogon::Patch});
  app.registerHandler(
      "/bans",
      [this](Request request) -> Task<Response> {
        co_return co_await ListBans(std::move(request));
      },
      {drogon::Get});
  app.registerHandler(
      "/bans",
      [this](Request request) -> Task<Response> {
        co_return co_await CreateBan(std::move(request));
      },
      {drogon::Post});
  app.registerHandler(
      "/bans/{id}",
      [this](Request request, std::string id) -> Task<Response> {
        co_return co_await ReviewBan(std::move(request), std::move(id));
      },
      {drogon::Patch});
  app.registerHandler(
      "/games",
      [this](Request request) -> Task<Response> {
        co_return co_await CreateGame(std::move(request));
      },
      {drogon::Post});
  app.registerHandler(
      "/games/{id}",
      [this](Request, std::string id) -> Task<Response> {
        co_return co_await GetGame(std::move(id));
      },
      {drogon::Get});
  app.registerHandler(
      "/games/{id}/updates",
      [this](Request request, std::string id) -> Task<Response> {
        auto first = co_await GetGame(id);
        if (first->statusCode() != drogon::k200OK) co_return first;

        auto response = drogon::HttpResponse::newAsyncStreamResponse(
            [this, id, first, connection = request->getConnectionPtr()](
                drogon::ResponseStreamPtr stream) {
              SendUpdates(id, first, std::move(stream), connection);
            });
        response->setContentTypeString("application/x-ndjson");
        response->addHeader("Cache-Control", "no-store");
        response->addHeader("X-Accel-Buffering", "no");
        co_return response;
      },
      {drogon::Get});
  app.registerHandler(
      "/games/{id}/join",
      [this](Request request, std::string id) -> Task<Response> {
        co_return co_await JoinGame(std::move(request), std::move(id));
      },
      {drogon::Post});
  app.registerHandler(
      "/games/{id}/messages",
      [this](Request request, std::string id) -> Task<Response> {
        co_return co_await PostMessage(std::move(request), std::move(id));
      },
      {drogon::Post});
  app.registerHandler(
      "/games/{id}/messages",
      [this](Request request, std::string id) -> Task<Response> {
        co_return co_await GetHistory(std::move(request), std::move(id), History::kMessages);
      },
      {drogon::Get});
  app.registerHandler(
      "/games/{id}/moves",
      [this](Request request, std::string id) -> Task<Response> {
        co_return co_await GetHistory(std::move(request), std::move(id), History::kMoves);
      },
      {drogon::Get});
  app.registerHandler(
      "/games/{id}/ban",
      [this](Request request, std::string id) -> Task<Response> {
        co_return co_await BanPlayer(std::move(request), std::move(id));
      },
      {drogon::Post});
  app.registerHandler(
      "/games/{id}/moves",
      [this](Request request, std::string id) -> Task<Response> {
        co_return co_await MakeMove(std::move(request), std::move(id));
      },
      {drogon::Post});
  app.registerHandler(
      "/games/{id}/finish",
      [this](Request request, std::string id) -> Task<Response> {
        co_return co_await FinishGame(std::move(request), std::move(id));
      },
      {drogon::Post});
}

void GameApi::RegisterMetrics(const std::string& prometheus_ip) {
  drogon::app().registerHandler(
      "/metrics",
      [this, prometheus_ip](Request request) -> Task<Response> {
        if (request->peerAddr().toIp() != prometheus_ip) {
          co_return drogon::HttpResponse::newNotFoundResponse(request);
        }
        std::ostringstream metrics;
        metrics << "# HELP mini_checkers_games_created_total Games created by this API process.\n"
                << "# TYPE mini_checkers_games_created_total counter\n"
                << "mini_checkers_games_created_total " << games_created_.load() << '\n'
                << "# HELP mini_checkers_moves_total Moves committed by this API process.\n"
                << "# TYPE mini_checkers_moves_total counter\n"
                << "mini_checkers_moves_total " << moves_.load() << '\n'
                << "# HELP mini_checkers_game_reads_total Successful game reads by data source.\n"
                << "# TYPE mini_checkers_game_reads_total counter\n"
                << "mini_checkers_game_reads_total{source=\"redis\"} " << redis_reads_.load() << '\n'
                << "mini_checkers_game_reads_total{source=\"postgres\"} " << postgres_reads_.load() << '\n';
        auto response = drogon::HttpResponse::newHttpResponse();
        response->setContentTypeString("text/plain; version=0.0.4; charset=utf-8");
        response->setBody(metrics.str());
        co_return response;
      }, {drogon::Get});
}

Task<GameApi::Response> GameApi::CreateGame(Request request) {
  std::string username;
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kPlay, &username)) {
    co_return denied;
  }
  const std::string request_id = RequestId(request);
  const std::string token = NewToken();
  GameState game;
  try {
    auto created = co_await InsertGame(username, token, request_id);
    if (!created) co_return ErrorResponse(drogon::k403Forbidden, "insufficient access role");
    game = std::move(*created);
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
  ++games_created_;
  co_await InvalidateCache(game.id);
  LOG_INFO << "game created game_id=" << game.id
           << " request_id=" << request_id;
  auto body = PlayerJoined(game, Side::kWhite, token);
  body["game"]["recent_moves"] = Json::Value(Json::arrayValue);
  body["game"]["messages"] = Json::Value(Json::arrayValue);
  body["game"]["has_older"] = false;
  co_return JsonResponse(drogon::k201Created, body);
}

Task<GameApi::Response> GameApi::JoinGame(Request request,
                                          std::string raw_game_id) {
  std::string username;
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kPlay, &username)) {
    co_return denied;
  }
  const auto game_id = NormalizeGameId(std::move(raw_game_id));
  if (!game_id) co_return GameNotFound();
  const std::string request_id = RequestId(request);
  const std::string token = NewToken();
  GameState game;
  game.id = *game_id;
  try {
    const auto joined = co_await AddOpponent(game, username, token, request_id);
    if (joined == JoinResult::kNotFound) co_return GameNotFound();
    if (joined == JoinResult::kNotWaiting) {
      co_return ErrorResponse(drogon::k409Conflict,
                              "the game is not waiting for a second player");
    }
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
  co_await InvalidateCache(*game_id);
  LOG_INFO << "player joined game_id=" << *game_id
           << " request_id=" << request_id;
  auto body = PlayerJoined(game, Side::kBlack, token);
  co_await AttachHistory(body["game"], 0);
  co_return JsonResponse(drogon::k200OK, body);
}

Task<GameApi::Response> GameApi::GetGame(std::string raw_game_id) {
  const auto game_id = NormalizeGameId(std::move(raw_game_id));
  if (!game_id) co_return GameNotFound();
  const std::string key = CacheKey(*game_id);

  std::string cache_status = "MISS";
  std::string marker;
  if (!redis_) {
    cache_status = "BYPASS";
  } else {
    try {
      auto cached = co_await redis_->execCommandCoro("GET %s", key.c_str());
      const auto value = cached.isNil() ? std::string{} : cached.asString();
      const bool pending = value.starts_with("loading:");
      // Never serve an old primary's snapshot after promotion, even if Redis
      // missed invalidation. The prefix stays private to the cache.
      const bool snapshot = value.size() > 9 && value[8] == ':' && !pending;
      const auto state = snapshot ? ParseJson(value.substr(9)) : Json::Value();
      if (state.isObject() && state["messages"].isArray() && state["recent_moves"].isArray() &&
          state["players"].isObject() &&
          state.get("rules_version", 0).asInt() == kRulesVersion) {
        const auto current = co_await db_->execSqlCoro(
            "SELECT left(pg_walfile_name(pg_current_wal_lsn()), 8) AS timeline, version "
            "FROM games WHERE id = $1::uuid", *game_id);
        if (current.empty()) co_return GameNotFound();
        if (current[0]["timeline"].as<std::string>() == value.substr(0, 8) &&
            current[0]["version"].as<int>() == state["version"].asInt()) {
          auto response = drogon::HttpResponse::newHttpResponse();
          response->setContentTypeCode(drogon::CT_APPLICATION_JSON);
          response->setBody(value.substr(9));
          response->addHeader("X-Cache", "HIT");
          ++redis_reads_;
          LOG_INFO << "game read game_id=" << *game_id << " cache=HIT";
          co_return response;
        }
      }
      if (cached.isNil()) {
        const auto ticket = "loading:" + drogon::utils::getUuid();
        auto claim = co_await redis_->execCommandCoro("SET %s %s NX EX 5", key.c_str(), ticket.c_str());
        if (!claim.isNil()) marker = ticket;
      } else if (!pending) {
        // Replace an obsolete cache format only if it has not changed.
        marker = value;
      }
    } catch (const std::exception& error) {
      LOG_WARN << "Redis read failed, falling back to PostgreSQL: "
               << error.what();
      cache_status = "BYPASS";
    }
  }

  Json::Value body;
  std::string timeline;
  try {
    if (!co_await LoadSnapshot(*game_id, body, timeline)) co_return GameNotFound();
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }

  if (!marker.empty()) {
    try {
      co_await redis_->execCommandCoro("EVAL %s 1 %s %s %s %d", kFillCache, key.c_str(),
                                       marker.c_str(), (timeline + ":" + Serialize(body)).c_str(),
                                       cache_ttl_seconds_);
    } catch (const std::exception& error) {
      LOG_WARN << "Redis write failed: " << error.what();
    }
  }
  ++postgres_reads_;
  LOG_INFO << "game read game_id=" << *game_id << " cache=" << cache_status;
  auto response = JsonResponse(drogon::k200OK, body);
  response->addHeader("X-Cache", cache_status);
  co_return response;
}

drogon::AsyncTask GameApi::SendUpdates(std::string game_id, Response snapshot,
                                       drogon::ResponseStreamPtr stream,
                                       std::weak_ptr<trantor::TcpConnection> connection) {
  auto* loop = trantor::EventLoop::getEventLoopOfCurrentThread();
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::minutes(5);
  try {
    while (snapshot->statusCode() == drogon::k200OK) {
      const auto& game = snapshot->getJsonObject();
      if (!game || !stream->send(Serialize(*game) + "\n") ||
          (*game)["status"] == "finished" || std::chrono::steady_clock::now() >= deadline) {
        co_return;
      }
      co_await drogon::sleepCoro(loop, std::chrono::seconds(3));
      if (connection.expired()) co_return;
      snapshot = co_await GetGame(game_id);
      // Redis and PostgreSQL may resume the coroutine on their own thread.
      co_await drogon::switchThreadCoro(loop);
    }
  } catch (const std::exception& error) {
    LOG_ERROR << "game updates stopped game_id=" << game_id << ": " << error.what();
  }
}

Task<GameApi::Response> GameApi::MakeMove(Request request,
                                          std::string raw_game_id) {
  std::string username;
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kPlay, &username)) {
    co_return denied;
  }
  const auto game_id = NormalizeGameId(std::move(raw_game_id));
  if (!game_id) co_return GameNotFound();
  const std::string token = request->getHeader("x-player-token");
  if (token.empty()) {
    co_return ErrorResponse(drogon::k401Unauthorized,
                            "the X-Player-Token header is required");
  }
  const auto json = request->getJsonObject();
  const auto from = json ? ParseCell((*json)["from"]) : std::nullopt;
  const auto to = json ? ParseCell((*json)["to"]) : std::nullopt;
  if (!from || !to) {
    co_return ErrorResponse(
        drogon::k400BadRequest,
        R"(expected a JSON body like {"from": [5, 0], "to": [4, 1]})");
  }
  const std::string request_id = RequestId(request);

  GameState game;
  int move_no = 0;
  try {
    if (!co_await LoadGame(*game_id, game)) co_return GameNotFound();

    const auto side = co_await FindPlayer(*game_id, username, token);
    if (!side) {
      co_return ErrorResponse(drogon::k403Forbidden, "invalid player token");
    }
    if (game.status != "active") {
      co_return ErrorResponse(drogon::k409Conflict, "the game is not active");
    }
    if (game.position.turn != *side) {
      co_return ErrorResponse(drogon::k409Conflict, "it is not your turn");
    }
    MoveResult outcome;
    if (const auto error = TryApplyMove(std::move(game.position), *from, *to, outcome)) {
      co_return ErrorResponse(drogon::k422UnprocessableEntity, *error);
    }

    game.position = std::move(outcome.position);
    game.status = outcome.winner ? "finished" : "active";
    game.winner = outcome.winner ? std::string(SideName(*outcome.winner)) : "";
    const Move move{*from, *to, outcome.captured_cell};
    const auto saved = co_await SaveMove(game, *side, move, outcome.promoted, request_id);
    if (!saved) co_return GameChanged();
    move_no = *saved;
    game.version += 1;
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }

  ++moves_;
  co_await InvalidateCache(*game_id);
  LOG_INFO << "move made game_id=" << *game_id << " move_no=" << move_no
           << " request_id=" << request_id;
  auto body = ToJson(game);
  co_await AttachHistory(body, move_no);
  co_return JsonResponse(drogon::k200OK, body);
}

Task<GameApi::Response> GameApi::FinishGame(Request request,
                                            std::string raw_game_id) {
  std::string username;
  if (auto denied = co_await CheckAccess(BearerHash(request), Access::kPlay, &username)) {
    co_return denied;
  }
  const auto game_id = NormalizeGameId(std::move(raw_game_id));
  if (!game_id) co_return GameNotFound();
  const std::string token = request->getHeader("x-player-token");
  if (token.empty()) {
    co_return ErrorResponse(drogon::k401Unauthorized,
                            "the X-Player-Token header is required");
  }
  const std::string request_id = RequestId(request);

  GameState game;
  try {
    if (!co_await LoadGame(*game_id, game)) co_return GameNotFound();

    const auto side = co_await FindPlayer(*game_id, username, token);
    if (!side) {
      co_return ErrorResponse(drogon::k403Forbidden, "invalid player token");
    }
    if (game.status == "finished") {
      co_return ErrorResponse(drogon::k409Conflict,
                              "the game is already finished");
    }
    // Finishing an active game means resigning: the opponent wins.
    // A game that nobody has joined yet is simply closed.
    game.winner =
        game.status == "active" ? std::string(SideName(Opponent(*side))) : "";
    ClearCapturedPieces(game.position);
    const auto version = co_await SaveFinish(game, request_id);
    if (!version) co_return GameChanged();
    game.status = "finished";
    game.version = *version;
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }

  co_await InvalidateCache(*game_id);
  LOG_INFO << "game finished game_id=" << *game_id
           << " request_id=" << request_id;
  auto body = ToJson(game);
  co_await AttachHistory(body);
  co_return JsonResponse(drogon::k200OK, body);
}

Task<> GameApi::InvalidateCache(const std::string& game_id) {
  if (!redis_) co_return;
  try {
    co_await redis_->execCommandCoro("DEL %s", CacheKey(game_id).c_str());
  } catch (const std::exception& error) {
    // The entry expires by TTL anyway; the write itself has succeeded.
    LOG_WARN << "Redis invalidation failed for game_id=" << game_id << ": "
             << error.what();
  }
}

}  // namespace mini_checkers
