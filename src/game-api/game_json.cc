#include "shls/game_state.h"

#include <json/json.h>

#include <locale>
#include <memory>
#include <string_view>
#include <stdexcept>

namespace mini_checkers {

Json::Value ParseJson(const std::string& text) {
  Json::Value value;
  Json::CharReaderBuilder builder;
  std::unique_ptr<Json::CharReader> reader(builder.newCharReader());
  std::string errors;
  if (!reader->parse(text.data(), text.data() + text.size(), &value, &errors)) {
    throw std::runtime_error("invalid stored JSON");
  }
  return value;
}

Json::Value CellJson(int index) {
  if (index < 0) return Json::Value();
  Json::Value cell(Json::arrayValue);
  cell.append(index / kBoardSize);
  cell.append(index % kBoardSize);
  return cell;
}

Json::Value ToJson(const GameState& game) {
  const auto& position = game.position;
  Json::Value json;
  json["game_id"] = game.id;
  json["status"] = game.status;
  if (!game.finish_reason.empty()) json["finish_reason"] = game.finish_reason;
  json["current_turn"] = std::string(SideName(position.turn));
  json["winner"] = game.winner.empty() ? Json::Value() : Json::Value(game.winner);
  json["players"]["white"] = game.white_username.empty() ? Json::Value() : Json::Value(game.white_username);
  json["players"]["black"] = game.black_username.empty() ? Json::Value() : Json::Value(game.black_username);
  json["version"] = game.version;
  Json::Value board(Json::arrayValue);
  for (int row = 0; row < kBoardSize; ++row) {
    board.append(position.board.substr(row * kBoardSize, kBoardSize));
  }
  json["board"] = board;
  json["rules_version"] = kRulesVersion;
  json["capture_from"] = CellJson(position.capture_from);
  json["captured_cells"] = Json::Value(Json::arrayValue);
  for (int index : position.captured) json["captured_cells"].append(CellJson(index));
  json["legal_moves"] = Json::Value(Json::arrayValue);
  if (game.status == "active") {
    for (const auto& move : LegalMoves(position)) {
      Json::Value value;
      value["from"] = CellJson(CellIndex(move.from));
      value["to"] = CellJson(CellIndex(move.to));
      value["capture"] = CellJson(move.captured_cell);
      json["legal_moves"].append(value);
    }
  }
  return json;
}

std::string Serialize(const Json::Value& value) {
  Json::StreamWriterBuilder builder;
  builder["indentation"] = "";
  return Json::writeString(builder, value);
}

bool ValidMessageText(const std::string& text) {
  if (text.empty() || text.find('\0') != std::string::npos) return false;
  // Count Unicode code points, including emoji, and reject malformed input.
  char32_t points[300];
  char32_t* end = points;
  const char* next = text.data();
  std::mbstate_t state{};
  const auto& utf8 = std::use_facet<std::codecvt<char32_t, char, std::mbstate_t>>(
      std::locale::classic());
  const auto result = utf8.in(state, text.data(), text.data() + text.size(), next,
                              points, points + 300, end);
  if (result != std::codecvt_base::ok || next != text.data() + text.size()) return false;
  const std::u32string_view value(points, end - points);
  // Some codecvt implementations accept unpaired UTF-16 surrogates.
  for (const auto point : value) {
    if (point >= 0xd800 && point <= 0xdfff) return false;
  }
  constexpr auto spaces = U" \t\r\n\f\v\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004"
                          U"\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff";
  return value.find_first_not_of(spaces) != std::u32string_view::npos;
}

std::optional<Cell> ParseCell(const Json::Value& value) {
  if (!value.isArray() || value.size() != 2 || !value[0].isInt() ||
      !value[1].isInt()) {
    return std::nullopt;
  }
  return Cell{value[0].asInt(), value[1].asInt()};
}

Json::Value PlayerJoined(const GameState& game, Side side,
                         const std::string& token) {
  Json::Value body;
  body["game_id"] = game.id;
  body["game"] = ToJson(game);
  body["side"] = std::string(SideName(side));
  body["player_token"] = token;
  return body;
}

}  // namespace mini_checkers
