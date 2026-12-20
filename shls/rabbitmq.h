/**
 * @file
 * @brief Подключение издателя и обработчика событий к RabbitMQ.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

/// @brief Непрозрачный тип соединения, определённый в rabbitmq-c.
struct amqp_connection_state_t_;

namespace mini_checkers {

/// @brief Настройки подключения одного сервиса к кластеру RabbitMQ на виртуальном хосте /.
struct RabbitMqConfig {
  std::string host;      ///< Адреса через запятую без пробелов и пустых элементов.
  int port = 5672;       ///< TCP-порт AMQP.
  std::string user;      ///< Имя пользователя брокера.
  std::string password;  ///< Пароль брокера.
  std::string queue;     ///< Имя долговечной кворумной очереди.

  /// @brief Читает настройки из окружения. Обязательны RABBITMQ_USER и RABBITMQ_PASSWORD.
  static RabbitMqConfig FromEnv();

  /// @brief Возвращает очередной адрес и сдвигает смещение по кругу.
  std::string NextHost(std::size_t& offset) const;
};

/// @brief Открывает TCP-соединение и задаёт таймауты подключения и записи.
bool OpenRabbitSocket(amqp_connection_state_t_* connection,
                      const std::string& host, int port);

/// @brief Выполняет вход и открывает канал. Очередь создаётся при настройке кластера.
bool OpenRabbitChannel(amqp_connection_state_t_* connection, std::uint16_t channel,
                       const RabbitMqConfig& config, int heartbeat_seconds);

}  // namespace mini_checkers
