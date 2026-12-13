#include "shls/rabbitmq.h"

#include "shls/environment.h"

namespace mini_checkers {

RabbitMqConfig RabbitMqConfig::FromEnv() {
  return {
      .host = Env("RABBITMQ_HOST", "rabbitmq,rabbitmq-2,rabbitmq-3"),
      .port = IntEnv("RABBITMQ_PORT", 5672),
      .user = Env("RABBITMQ_USER", "mini_checkers"),
      .password = RequiredEnv("RABBITMQ_PASSWORD"),
      .queue = Env("EVENTS_QUEUE", "game.events.quorum"),
  };
}

std::string RabbitMqConfig::NextHost(std::size_t& offset) const {
  const auto end = host.find(',', offset);
  auto address = host.substr(offset, end - offset);
  offset = end == std::string::npos ? 0 : end + 1;
  return address;
}

}  // namespace mini_checkers
