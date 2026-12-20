#include "shls/event_worker.h"

#include <rabbitmq-c/amqp.h>
#include <sys/time.h>

#include <chrono>
#include <cstdio>
#include <ctime>
#include <fstream>
#include <stdexcept>
#include <string>
#include <thread>

namespace mini_checkers::worker {
namespace {

constexpr amqp_channel_t kChannel = 1;
constexpr int kHeartbeatSeconds = 30;
constexpr std::uint16_t kPrefetchCount = 10;

void MarkProgress() {
  std::ofstream file("/tmp/event-worker-heartbeat.new");
  file << std::time(nullptr);
  file.close();
  if (!file || std::rename("/tmp/event-worker-heartbeat.new", kHeartbeatFile)) {
    throw std::runtime_error("cannot update worker heartbeat");
  }
}

bool Connect(amqp_connection_state_t connection, const RabbitMqConfig& config,
             const std::string& host) {
  return OpenRabbitSocket(connection, host, config.port) &&
         OpenRabbitChannel(connection, kChannel, config, kHeartbeatSeconds) &&
         amqp_basic_qos(connection, kChannel, 0, kPrefetchCount, 0) !=
             nullptr &&
         amqp_basic_consume(connection, kChannel,
                            amqp_cstring_bytes(config.queue.c_str()),
                            amqp_empty_bytes, 0, 0, 0,
                            amqp_empty_table) != nullptr;
}

void Consume(amqp_connection_state_t connection, const std::atomic<bool>& stop,
             std::uint64_t& processed_total) {
  while (!stop) {
    amqp_maybe_release_buffers(connection);
    amqp_envelope_t envelope{};
    timeval timeout{1, 0};
    const amqp_rpc_reply_t reply =
        amqp_consume_message(connection, &envelope, &timeout, 0);
    if (reply.reply_type == AMQP_RESPONSE_LIBRARY_EXCEPTION &&
        reply.library_error == AMQP_STATUS_TIMEOUT) {
      MarkProgress();
      continue;
    }
    if (reply.reply_type != AMQP_RESPONSE_NORMAL) {
      if (!stop) Log("warn", "connection to RabbitMQ lost");
      return;
    }
    if (!LogEvent(envelope, ++processed_total)) {
      amqp_destroy_envelope(&envelope);
      throw std::runtime_error("event log write failed; message not acknowledged");
    }
    const int ack = amqp_basic_ack(connection, envelope.channel,
                                   envelope.delivery_tag, 0);
    amqp_destroy_envelope(&envelope);
    if (ack != AMQP_STATUS_OK) {
      Log("warn", "failed to acknowledge a message");
      return;
    }
    MarkProgress();
  }
}

}  // namespace

void RunConsumer(const RabbitMqConfig& config, const std::atomic<bool>& stop) {
  std::uint64_t processed_total = 0;
  std::size_t next_host = 0;
  while (!stop) {
    const auto host = config.NextHost(next_host);
    amqp_connection_state_t connection = amqp_new_connection();
    if (Connect(connection, config, host)) {
      MarkProgress();
      LogConnected(config.queue, host);
      Consume(connection, stop, processed_total);
      if (stop) {
        amqp_channel_close(connection, kChannel, AMQP_REPLY_SUCCESS);
        amqp_connection_close(connection, AMQP_REPLY_SUCCESS);
      }
    } else {
      LogRetry(host);
    }
    std::remove(kHeartbeatFile);
    amqp_destroy_connection(connection);
    for (int i = 0; i < 20 && !stop; ++i) {
      std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
  }
  LogStopped(processed_total);
}

}  // namespace mini_checkers::worker
