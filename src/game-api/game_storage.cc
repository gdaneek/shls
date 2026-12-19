#include "shls/game_api.h"

#include <drogon/orm/Exception.h>

#include <charconv>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <utility>

namespace mini_checkers {
namespace {

constexpr char kSelectGame[] = R"sql(
    SELECT g.*, w.username AS white_username, b.username AS black_username
    FROM games g
    LEFT JOIN game_players w ON w.game_id = g.id AND w.side = 'white'
    LEFT JOIN game_players b ON b.game_id = g.id AND b.side = 'black'
    WHERE g.id = $1::uuid)sql";

constexpr int kMessagePageSize = 30;
constexpr int kMovePageSize = 100;

// Fetch one extra row with the same index scan to signal an older page.
constexpr char kMessagePage[] = R"sql((
      SELECT coalesce(json_agg(m ORDER BY m.id), '[]')
      FROM (
        SELECT id, username, type, text, created_at
        FROM game_messages
        WHERE game_id = g.id AND ($2::bigint = 0 OR id < $2)
        ORDER BY id DESC LIMIT $3::int
      ) m
    ) AS messages)sql";

// Each jump in a capture sequence occupies its own numbered row.
constexpr char kMoveRows[] = R"sql((
      SELECT coalesce(json_agg(m ORDER BY m.move_no), '[]')
      FROM (
        SELECT move_no, player_side AS side,
               ARRAY[from_cell / 8, from_cell % 8] AS "from",
               ARRAY[to_cell / 8, to_cell % 8] AS "to",
               CASE WHEN captured_cell IS NOT NULL
                    THEN ARRAY[captured_cell / 8, captured_cell % 8] END AS capture,
               promoted
        FROM moves
        WHERE game_id = g.id)sql";

const std::string kReadMessages = std::string("SELECT ") + kMessagePage +
                                  " FROM games g WHERE g.id = $1::uuid";
const std::string kReadMoves = std::string("SELECT ") + kMoveRows + R"sql(
          AND ($2::bigint = 0 OR move_no < $2)
        ORDER BY move_no DESC LIMIT $3::int
      ) m
    ) AS moves FROM games g WHERE g.id = $1::uuid)sql";

// A concurrent move must not appear in the response to an earlier one.
const std::string kHistory = std::string(kMessagePage) + ", " + kMoveRows + R"sql(
          AND ($4::int = -1 OR move_no <= $4)
        ORDER BY move_no DESC LIMIT 12
      ) m
    ) AS recent_moves)sql";
const std::string kReadHistory = "SELECT " + kHistory + " FROM games g WHERE g.id = $1::uuid";
const std::string kSnapshot = "SELECT g.*, " + kHistory +
                              " FROM (" + kSelectGame + ") g";

// Comparing the names excludes both self-play and games with an unknown account.
constexpr char kLeaderboard[] = R"sql(
    WITH totals AS (
      SELECT p.username, count(*) AS games,
             count(*) FILTER (WHERE p.side = g.winner) AS wins
      FROM games g
      JOIN game_players p ON p.game_id = g.id
      JOIN game_players opponent ON opponent.game_id = g.id AND opponent.side <> p.side
      WHERE g.status = 'finished' AND g.winner IS NOT NULL
        AND p.username <> opponent.username
      GROUP BY p.username)
    SELECT username, games, wins, games - wins AS losses,
           round(100.0 * wins / games, 1) AS win_rate
    FROM totals
    ORDER BY wins DESC, losses ASC, username COLLATE "C"
    LIMIT 10)sql";

constexpr char kCreateGame[] = R"sql(
    WITH created AS (
      INSERT INTO games (status, board, current_turn)
      SELECT 'waiting', $1, 'white' WHERE can_enter_game($4)
      RETURNING *), player AS (
      INSERT INTO game_players (game_id, side, token_hash, username)
      SELECT id, 'white', $2, $4 FROM created RETURNING game_id, username), event AS (
      INSERT INTO outbox_events (game_id, type, request_id)
      SELECT game_id, 'game.created', $3 FROM player)
    SELECT created.*, player.username AS white_username, NULL::text AS black_username
    FROM created JOIN player ON player.game_id = created.id)sql";

constexpr char kJoinGame[] = R"sql(
    WITH entrant AS MATERIALIZED (
      SELECT can_enter_game($4) AS allowed
    ), joined AS (
      UPDATE games SET status = 'active', version = version + 1,
                       updated_at = now()
      WHERE id = $1::uuid AND status = 'waiting' AND (SELECT allowed FROM entrant)
      RETURNING *), player AS (
      INSERT INTO game_players (game_id, side, token_hash, username)
      SELECT id, 'black', $2, $4 FROM joined RETURNING game_id, username), event AS (
      INSERT INTO outbox_events (game_id, type, request_id)
      SELECT game_id, 'player.joined', $3 FROM player)
    SELECT joined.*, w.username AS white_username, player.username AS black_username
    FROM joined JOIN player ON player.game_id = joined.id
    LEFT JOIN game_players w ON w.game_id = joined.id AND w.side = 'white')sql";

// The version check makes the update atomic with respect to concurrent moves:
// only one of two requests based on the same version can succeed.
constexpr char kMakeMove[] = R"sql(
    WITH updated AS (
      UPDATE games SET board = $2, current_turn = $3, version = version + 1,
                       updated_at = now(), capture_from = NULLIF($9, -1),
                       captured_cells = $10::jsonb, status = $11, winner = NULLIF($12, '')
      WHERE id = $1::uuid AND version = $4 AND status = 'active'
      RETURNING id), moved AS (
      INSERT INTO moves (game_id, move_no, player_side, from_cell, to_cell, captured_cell, promoted)
      SELECT id, (SELECT count(*) + 1 FROM moves WHERE game_id = $1::uuid)::int,
             $5, $6, $7, NULLIF($14, -1), $15 FROM updated RETURNING game_id, move_no), event AS (
      INSERT INTO outbox_events (game_id, type, request_id, data)
      SELECT game_id, 'move.made', $8,
             $13::jsonb || jsonb_build_object('move_no', move_no, 'side', $5::text,
               'from', jsonb_build_array($6::int / 8, $6::int % 8),
               'to', jsonb_build_array($7::int / 8, $7::int % 8),
               'version', $4::int + 1)
      FROM moved), finished_event AS (
      INSERT INTO outbox_events (game_id, type, request_id, data)
      SELECT game_id, 'game.finished', $8,
             jsonb_build_object('winner', $12::text, 'version', $4::int + 1)
      FROM moved WHERE $11 = 'finished')
    SELECT move_no FROM moved)sql";

constexpr char kFinishGame[] = R"sql(
    WITH finished AS (
    UPDATE games SET status = 'finished', winner = NULLIF($2, ''),
                     version = version + 1, updated_at = now(), board = $5,
                     capture_from = NULL, captured_cells = '[]'
    WHERE id = $1::uuid AND version = $3 AND status <> 'finished'
    RETURNING id, version, winner), event AS (
      INSERT INTO outbox_events (game_id, type, request_id, data)
      SELECT id, 'game.finished', $4,
             jsonb_build_object('winner', winner, 'version', version)
      FROM finished)
    SELECT version FROM finished)sql";

GameState ReadGameState(const drogon::orm::Row& row) {
  GameState game;
  game.id = row["id"].as<std::string>();
  game.status = row["status"].as<std::string>();
  game.position.board = row["board"].as<std::string>();
  game.position.turn = ParseSide(row["current_turn"].as<std::string>()).value();
  if (!row["winner"].isNull()) game.winner = row["winner"].as<std::string>();
  if (!row["finish_reason"].isNull()) game.finish_reason = row["finish_reason"].as<std::string>();
  game.version = row["version"].as<int>();
  if (!row["white_username"].isNull()) game.white_username = row["white_username"].as<std::string>();
  if (!row["black_username"].isNull()) game.black_username = row["black_username"].as<std::string>();
  if (!row["capture_from"].isNull()) {
    game.position.capture_from = row["capture_from"].as<int>();
  }
  for (const auto& index : ParseJson(row["captured_cells"].as<std::string>())) {
    game.position.captured.push_back(index.asInt());
  }
  return game;
}

void AddPage(const drogon::orm::Row& row, Json::Value& body, const char* field, int page_size) {
  auto page = ParseJson(row[field].as<std::string>());
  const bool has_older = page.size() > static_cast<Json::ArrayIndex>(page_size);
  if (has_older) {
    Json::Value discarded;
    page.removeIndex(0, &discarded);
  }
  body[field] = std::move(page);
  body["has_older"] = has_older;
}

void AddHistory(const drogon::orm::Row& row, Json::Value& body) {
  AddPage(row, body, "messages", kMessagePageSize);
  body["recent_moves"] = ParseJson(row["recent_moves"].as<std::string>());
}

}  // namespace

using drogon::Task;

void GameApi::CreateSchema(const std::string& path) {
  std::ifstream file(path);
  if (!file) throw std::runtime_error("cannot open SQL schema: " + path);
  const std::string schema{std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
  if (file.bad() || schema.find_first_not_of(" \t\r\n") == std::string::npos) {
    throw std::runtime_error("SQL schema is unreadable or empty: " + path);
  }
  db_->execSqlSync(schema);
}

Task<std::optional<GameState>> GameApi::InsertGame(const std::string& username, const std::string& token,
                                                  const std::string& request_id) {
  auto result = co_await db_->execSqlCoro(kCreateGame, InitialBoard(), HashToken(token),
                                        request_id, username);
  if (result.empty()) co_return std::nullopt;
  co_return ReadGameState(result[0]);
}

Task<GameApi::JoinResult> GameApi::AddOpponent(GameState& game,
                                               const std::string& username,
                                               const std::string& token,
                                               const std::string& request_id) {
  auto joined = co_await db_->execSqlCoro(kJoinGame, game.id, HashToken(token), request_id, username);
  if (!joined.empty()) {
    game = ReadGameState(joined[0]);
    co_return JoinResult::kJoined;
  }
  auto existing = co_await db_->execSqlCoro("SELECT 1 FROM games WHERE id = $1::uuid", game.id);
  co_return existing.empty() ? JoinResult::kNotFound : JoinResult::kNotWaiting;
}

Task<bool> GameApi::LoadGame(const std::string& game_id, GameState& game) {
  auto result = co_await db_->execSqlCoro(kSelectGame, game_id);
  if (result.empty()) co_return false;
  game = ReadGameState(result[0]);
  co_return true;
}

Task<GameApi::Response> GameApi::GetHistory(Request request, std::string raw_game_id,
                                            History history) {
  const auto game_id = NormalizeGameId(std::move(raw_game_id));
  if (!game_id) co_return GameNotFound();
  const bool moves = history == History::kMoves;
  std::int64_t before = 0;
  if (request->parameters().contains("before")) {
    const auto& value = request->getParameter("before");
    const auto end = value.data() + value.size();
    const auto parsed = std::from_chars(value.data(), end, before);
    if (parsed.ec != std::errc{} || parsed.ptr != end || before <= 0) {
      co_return ErrorResponse(drogon::k400BadRequest,
                              moves ? "invalid move cursor" : "invalid message cursor");
    }
  }
  try {
    const int size = moves ? kMovePageSize : kMessagePageSize;
    auto rows = co_await db_->execSqlCoro(moves ? kReadMoves : kReadMessages,
                                          *game_id, before, size + 1);
    if (rows.empty()) co_return GameNotFound();
    Json::Value body;
    AddPage(rows[0], body, moves ? "moves" : "messages", size);
    co_return JsonResponse(drogon::k200OK, body);
  } catch (const drogon::orm::DrogonDbException& error) {
    co_return ServiceUnavailable(error.base().what());
  }
}

Task<> GameApi::AttachHistory(Json::Value& state, int last_move) {
  // A failed history lookup must not hide a committed move or a new side token.
  try {
    auto rows = co_await db_->execSqlCoro(kReadHistory, state["game_id"].asString(),
                                          std::int64_t{0}, kMessagePageSize + 1, last_move);
    if (!rows.empty()) {
      AddHistory(rows[0], state);
      co_return;
    }
  } catch (const drogon::orm::DrogonDbException& error) {
    LOG_WARN << "history unavailable after game update: " << error.base().what();
  }
  state["messages"] = Json::Value(Json::arrayValue);
  state["has_older"] = false;
  state["recent_moves"] = Json::Value(Json::arrayValue);
}

Task<bool> GameApi::LoadSnapshot(const std::string& game_id, Json::Value& body) {
  auto rows = co_await db_->execSqlCoro(kSnapshot, game_id, std::int64_t{0},
                                        kMessagePageSize + 1, -1);
  if (rows.empty()) co_return false;
  body = ToJson(ReadGameState(rows[0]));
  AddHistory(rows[0], body);
  co_return true;
}

Task<Json::Value> GameApi::LoadLeaderboard() {
  const auto rows = co_await db_->execSqlCoro(kLeaderboard);
  Json::Value leaders(Json::arrayValue);
  for (const auto& row : rows) {
    Json::Value entry;
    entry["username"] = row["username"].as<std::string>();
    entry["games"] = row["games"].as<Json::Int64>();
    entry["wins"] = row["wins"].as<Json::Int64>();
    entry["losses"] = row["losses"].as<Json::Int64>();
    entry["win_rate"] = row["win_rate"].as<double>();
    leaders.append(std::move(entry));
  }
  co_return leaders;
}

Task<std::optional<Side>> GameApi::FindPlayer(const std::string& game_id,
                                              const std::string& username,
                                              const std::string& token) {
  auto result = co_await db_->execSqlCoro(
      "SELECT side FROM game_players WHERE game_id = $1::uuid AND "
      "token_hash = $2 AND (username = $3 OR username IS NULL)",
      game_id, HashToken(token), username);
  if (result.empty()) co_return std::nullopt;
  co_return ParseSide(result[0]["side"].as<std::string>());
}

Task<std::optional<int>> GameApi::SaveMove(const GameState& game, Side mover, Move move,
                                            bool promoted, const std::string& request_id) {
  const auto& position = game.position;
  Json::Value captured(Json::arrayValue);
  for (int index : position.captured) captured.append(index);
  Json::Value data;
  data["captured_cell"] = CellJson(move.captured_cell);
  data["promoted"] = promoted;
  data["capture_from"] = CellJson(position.capture_from);
  auto moved = co_await db_->execSqlCoro(
      kMakeMove, game.id, position.board, std::string(SideName(position.turn)),
      game.version, std::string(SideName(mover)), CellIndex(move.from), CellIndex(move.to),
      request_id, position.capture_from, Serialize(captured), game.status,
      game.winner, Serialize(data), move.captured_cell, promoted);
  if (moved.empty()) co_return std::nullopt;
  co_return moved[0]["move_no"].as<int>();
}

Task<std::optional<int>> GameApi::SaveFinish(const GameState& game,
                                              const std::string& request_id) {
  auto result = co_await db_->execSqlCoro(kFinishGame, game.id, game.winner, game.version,
                                          request_id, game.position.board);
  if (result.empty()) co_return std::nullopt;
  co_return result[0]["version"].as<int>();
}

}  // namespace mini_checkers
