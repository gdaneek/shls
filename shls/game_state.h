/**
 * @file
 * @brief Состояние партии и его представление в HTTP, кеше и событиях.
 */
#pragma once

#include <json/value.h>

#include <optional>
#include <string>

#include "shls/game_rules.h"

namespace mini_checkers {

/// @brief Версия формата кеша с поддержкой продолжения взятия.
inline constexpr int kRulesVersion = 2;

/// @brief Партия, прочитанная из PostgreSQL или подготовленная к записи.
struct GameState {
  std::string id;      ///< UUID партии.
  std::string status;  ///< waiting, active или finished.
  Position position;   ///< Доска, очередь хода и цепочка взятий.
  std::string winner;  ///< Сторона победителя или пустая строка.
  std::string finish_reason;  ///< ban для партии, закрытой при блокировке.
  int version = 0;     ///< Версия строки для проверки конкурентной записи.
  std::string white_username;  ///< Имя белых, пустое для старых партий.
  std::string black_username;  ///< Имя чёрных, пустое до входа или для старых партий.
};

/// @brief Читает JSON из кеша или поля PostgreSQL.
Json::Value ParseJson(const std::string& text);
/// @brief Кодирует JSON без отступов.
std::string Serialize(const Json::Value& value);
/// @brief Возвращает координаты клетки или JSON null для отсутствующей клетки.
Json::Value CellJson(int index);
/// @brief Проверяет непустой текст UTF-8 длиной до 300 символов без нулевого байта.
bool ValidMessageText(const std::string& text);
/// @brief Читает пару целых координат из запроса.
std::optional<Cell> ParseCell(const Json::Value& value);
/// @brief Формирует состояние доски и допустимые ходы для ответа и кеша.
Json::Value ToJson(const GameState& game);
/// @brief Возвращает позицию и одноразовую выдачу токена вне публичного состояния.
Json::Value PlayerJoined(const GameState& game, Side side, const std::string& token);

}  // namespace mini_checkers
