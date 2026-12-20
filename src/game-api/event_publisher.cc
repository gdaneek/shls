#include "shls/event_publisher.h"

#include <rabbitmq-c/amqp.h>
#include <sys/time.h>
#include <trantor/utils/Logger.h>

#include <chrono>
#include <utility>

namespace mini_checkers {
namespace {

constexpr amqp_channel_t kChannel = 1;
constexpr auto kRetryDelay = std::chrono::seconds(1);
constexpr timeval kConfirmTimeout{5, 0};

amqp_bytes_t ToBytes(const std::string& value) {
  return amqp_bytes_t{value.size(), const_cast<char*>(value.data())};
}

}  // namespace

EventPublisher::EventPublisher(Config config, drogon::orm::DbClientPtr db,
                               drogon::nosql::RedisClientPtr redis)
    : config_(std::move(config)), db_(std::move(db)), redis_(std::move(redis)) {}

void EventPublisher::Start() { thread_ = std::thread([this] { Run(); }); }

EventPublisher::~EventPublisher() {
  {
    std::lock_guard lock(mutex_);
    stopping_ = true;
  }
  cv_.notify_all();
  if (thread_.joinable()) thread_.join();
}

void EventPublisher::Run() {
  while (true) {
    {
      std::lock_guard lock(mutex_);
      if (stopping_) break;
    }
    try {
      if (PublishNext()) continue;
    } catch (const drogon::orm::DrogonDbException&) {
      LOG_WARN << "outbox storage unavailable, retrying";
    } catch (const std::exception&) {
      LOG_ERROR << "outbox iteration failed, retrying";
    }
    WaitBeforeRetry();
  }
  Disconnect();  // Pending rows remain durable; no shutdown flush needed.
}

bool EventPublisher::PublishNext() {
  // Idle replicas need neither a transaction nor a lock.
  if (db_->execSqlSync("SELECT 1 FROM outbox_events LIMIT 1").empty()) {
    return false;
  }

  auto transaction = db_->newTransaction();
  const auto lock = transaction->execSqlSync(
      "SELECT pg_try_advisory_xact_lock('outbox_events'::regclass::bigint)");
  if (!lock[0][0].as<bool>()) return false;

  // Read the head with a fresh snapshot after getting the lock. The other
  // publisher may have committed its DELETE since our initial check.
  const auto rows = transaction->execSqlSync(
      "SELECT event_id::text, game_id::text, type, "
      "jsonb_build_object('event_id', event_id, 'game_id', game_id, "
      "'type', type, 'request_id', request_id, 'occurred_at', created_at, "
      "'data', data)::text AS body FROM outbox_events "
      "ORDER BY sequence LIMIT 1");
  if (rows.empty()) return false;

  const auto row = rows[0];
  const Message message{row["type"].as<std::string>(),
                        row["event_id"].as<std::string>(),
                        row["body"].as<std::string>()};
  // Replay also covers a crash between COMMIT and cache invalidation.
  if (redis_) {
    try {
      const auto key = "game:" + row["game_id"].as<std::string>();
      redis_->execCommandSync(
          [](const auto& result) { return result.asInteger(); },
          "DEL %s", key.c_str());
    } catch (const std::exception&) {
      LOG_WARN << "outbox cache invalidation unavailable";
    }
  }

  if (!connection_ && !Connect()) return false;
  if (!Send(message)) {
    LOG_WARN << "RabbitMQ publication unconfirmed, retrying event_id=" << message.event_id;
    Disconnect();
    return false;
  }
  transaction->execSqlSync("DELETE FROM outbox_events WHERE event_id = $1::uuid",
                           message.event_id);
  LOG_INFO << "event published type=" << message.type
           << " event_id=" << message.event_id;
  return true;
}

bool EventPublisher::Connect() {
  const auto host = config_.NextHost(next_host_);
  connection_ = amqp_new_connection();
  if (!OpenRabbitSocket(connection_, host, config_.port)) {
    LOG_WARN << "RabbitMQ is unavailable at " << host << ":"
             << config_.port;
    Disconnect();
    return false;
  }
  if (!OpenRabbitChannel(connection_, kChannel, config_, 0) ||
      amqp_confirm_select(connection_, kChannel) == nullptr) {
    LOG_WARN << "RabbitMQ login or publisher channel setup failed";
    Disconnect();
    return false;
  }
  LOG_INFO << "connected to RabbitMQ host=" << host << ", queue=" << config_.queue;
  return true;
}

void EventPublisher::Disconnect() {
  if (connection_ == nullptr) return;
  amqp_destroy_connection(connection_);
  connection_ = nullptr;
}

bool EventPublisher::Send(const Message& message) {
  amqp_basic_properties_t properties{};
  properties._flags = AMQP_BASIC_CONTENT_TYPE_FLAG |
                      AMQP_BASIC_DELIVERY_MODE_FLAG |
                      AMQP_BASIC_MESSAGE_ID_FLAG | AMQP_BASIC_TYPE_FLAG;
  properties.content_type = amqp_cstring_bytes("application/json");
  properties.delivery_mode = AMQP_DELIVERY_PERSISTENT;
  properties.message_id = ToBytes(message.event_id);
  properties.type = ToBytes(message.type);

  // An unroutable mandatory message gets basic.return before the broker ACK.
  // rabbitmq-c reports that frame as AMQP_STATUS_UNEXPECTED_STATE. PublishNext
  // then closes the connection, discarding the late ACK and keeping the row.
  if (amqp_basic_publish(connection_, kChannel, amqp_cstring_bytes("game.events"),
                         amqp_cstring_bytes(config_.queue.c_str()),
                         /*mandatory=*/true, /*immediate=*/false,
                         &properties, ToBytes(message.body)) != AMQP_STATUS_OK) {
    return false;
  }
  amqp_publisher_confirm_t confirm{};
  const amqp_rpc_reply_t reply =
      amqp_publisher_confirm_wait(connection_, &kConfirmTimeout, &confirm);
  if (reply.reply_type != AMQP_RESPONSE_NORMAL || confirm.channel != kChannel ||
      confirm.method != AMQP_BASIC_ACK_METHOD) {
    return false;
  }
  amqp_maybe_release_buffers(connection_);
  return true;
}

void EventPublisher::WaitBeforeRetry() {
  std::unique_lock lock(mutex_);
  cv_.wait_for(lock, kRetryDelay, [this] { return stopping_; });
}

}  // namespace mini_checkers
