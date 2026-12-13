/**
 * @file
 * @brief Подключение издателя и обработчика событий к RabbitMQ.
 */
#pragma once

#include <cstddef>
#include <string>

namespace mini_checkers {

/// @brief Брокеры используют общий порт, учётные данные и виртуальный хост /.
struct RabbitMqConfig {
  std::string host;      ///< Адреса через запятую без пробелов и пустых элементов.
  int port = 5672;       ///< TCP-порт AMQP.
  std::string user;      ///< Имя пользователя брокера.
  std::string password;  ///< Пароль брокера.
  std::string queue;     ///< Имя долговечной кворумной очереди.

  /// @brief Читает настройки из окружения. Пароль обязателен.
  static RabbitMqConfig FromEnv();

  /// @brief Возвращает очередной адрес и сдвигает смещение по кругу.
  std::string NextHost(std::size_t& offset) const;
};

}  // namespace mini_checkers
