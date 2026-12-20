/**
 * @file
 * @brief Получение сообщений RabbitMQ и запись событий в журнал worker.
 */
#pragma once

#include <atomic>
#include <cstdint>
#include <string_view>

#include "shls/rabbitmq.h"

/// @brief Конверт доставленного сообщения из rabbitmq-c.
struct amqp_envelope_t_;

namespace mini_checkers::worker {

/// @brief Время последнего успешного обращения к брокеру.
inline constexpr char kHeartbeatFile[] = "/tmp/event-worker-heartbeat";

/// @brief Подписывается на готовую очередь и повторяет подключение, если она недоступна.
void RunConsumer(const RabbitMqConfig& config, const std::atomic<bool>& stop);

/// @brief Записывает диагностическое сообщение в формате JSON.
void Log(std::string_view level, std::string_view message);
/// @brief Записывает имя очереди и адрес брокера при успешной подписке.
void LogConnected(std::string_view queue, std::string_view host);
/// @brief Записывает адрес недоступного брокера.
void LogRetry(std::string_view host);
/// @brief При остановке записывает число обработанных сообщений.
void LogStopped(std::uint64_t processed_total);
/// @brief Возвращает true, если строка события успешно записана и сброшена в stdout.
bool LogEvent(const amqp_envelope_t_& envelope, std::uint64_t processed_total);

}  // namespace mini_checkers::worker
