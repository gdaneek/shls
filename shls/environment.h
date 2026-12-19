/**
 * @file
 * @brief Чтение параметров запуска сервисов.
 */
#pragma once

#include <cstdlib>
#include <stdexcept>
#include <string>

namespace mini_checkers {

/// @brief Возвращает запасное значение для пустой или отсутствующей переменной.
inline std::string Env(const char* name, const std::string& fallback) {
  const char* value = std::getenv(name);
  return value != nullptr && *value != '\0' ? value : fallback;
}

/// @brief Читает обязательную настройку, при отсутствии сообщает её имя.
inline std::string RequiredEnv(const char* name) {
  const std::string value = Env(name, "");
  if (value.empty()) {
    throw std::runtime_error(std::string("environment variable ") + name +
                             " is required");
  }
  return value;
}

/// @brief Читает целочисленную настройку с заданным значением по умолчанию.
inline int IntEnv(const char* name, int fallback) {
  return std::stoi(Env(name, std::to_string(fallback)));
}

}  // namespace mini_checkers
