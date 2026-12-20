#include "shls/rabbitmq.h"

#include <rabbitmq-c/amqp.h>
#include <rabbitmq-c/tcp_socket.h>
#include <sys/socket.h>

#include "shls/environment.h"

namespace mini_checkers {

RabbitMqConfig RabbitMqConfig::FromEnv() {
  return {
      .host = Env("RABBITMQ_HOST", "rabbitmq,rabbitmq-2,rabbitmq-3"),
      .port = IntEnv("RABBITMQ_PORT", 5672),
      .user = RequiredEnv("RABBITMQ_USER"),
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

bool OpenRabbitSocket(amqp_connection_state_t connection,
                      const std::string& host, int port) {
  constexpr timeval kNetworkTimeout{5, 0};
  amqp_socket_t* socket = amqp_tcp_socket_new(connection);
  if (socket == nullptr ||
      amqp_socket_open_noblock(socket, host.c_str(), port, &kNetworkTimeout) !=
          AMQP_STATUS_OK) {
    return false;
  }
  amqp_set_rpc_timeout(connection, &kNetworkTimeout);
  amqp_set_handshake_timeout(connection, &kNetworkTimeout);
  // Bound blocking writes even if a connected broker stops reading.
  setsockopt(amqp_get_sockfd(connection), SOL_SOCKET, SO_SNDTIMEO,
             &kNetworkTimeout, sizeof(kNetworkTimeout));
  return true;
}

bool OpenRabbitChannel(amqp_connection_state_t connection, amqp_channel_t channel,
                       const RabbitMqConfig& config, int heartbeat_seconds) {
  const auto login = amqp_login(connection, "/", 0, AMQP_DEFAULT_FRAME_SIZE,
                                heartbeat_seconds, AMQP_SASL_METHOD_PLAIN,
                                config.user.c_str(), config.password.c_str());
  return login.reply_type == AMQP_RESPONSE_NORMAL &&
         amqp_channel_open(connection, channel) != nullptr;
}

}  // namespace mini_checkers
