#include "shls/event_worker.h"

#include <rabbitmq-c/amqp.h>

#include <cstdio>
#include <ctime>
#include <iostream>
#include <string>

namespace mini_checkers::worker {
namespace {

std::string JsonEscape(std::string_view text) {
  std::string escaped;
  for (unsigned char c : text) {
    switch (c) {
      case '"':
        escaped += "\\\"";
        break;
      case '\\':
        escaped += "\\\\";
        break;
      case '\n':
        escaped += "\\n";
        break;
      default:
        if (c < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", c);
          escaped += buffer;
        } else {
          escaped += static_cast<char>(c);
        }
    }
  }
  return escaped;
}

std::string NowUtc() {
  const std::time_t now = std::time(nullptr);
  std::tm utc{};
  gmtime_r(&now, &utc);
  char buffer[sizeof("2026-01-01T00:00:00Z")];
  std::strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &utc);
  return buffer;
}

// `fields` is a pre-rendered JSON fragment such as `,"key":"value"`.
void WriteLog(std::string_view level, std::string_view message,
              const std::string& fields = "") {
  std::cout << R"({"ts":")" << NowUtc() << R"(","service":"event-worker",)"
            << R"("level":")" << level << R"(","msg":")" << JsonEscape(message)
            << '"' << fields << '}' << std::endl;
}

std::string ToString(amqp_bytes_t bytes) {
  return std::string(static_cast<const char*>(bytes.bytes), bytes.len);
}

std::string Property(const amqp_basic_properties_t& properties,
                     amqp_flags_t flag, amqp_bytes_t value) {
  return (properties._flags & flag) != 0 ? ToString(value) : "";
}

}  // namespace

void Log(std::string_view level, std::string_view message) {
  WriteLog(level, message);
}

void LogConnected(std::string_view queue, std::string_view host) {
  WriteLog("info", "consuming events",
           R"(,"queue":")" + JsonEscape(queue) + R"(","host":")" +
               JsonEscape(host) + '"');
}

void LogRetry(std::string_view host) {
  WriteLog("warn", "RabbitMQ is unavailable, retrying",
           R"(,"host":")" + JsonEscape(host) + '"');
}

void LogStopped(std::uint64_t processed_total) {
  WriteLog("info", "stopped",
           R"(,"processed_total":)" + std::to_string(processed_total));
}

bool LogEvent(const amqp_envelope_t& envelope, std::uint64_t processed_total) {
  const auto& properties = envelope.message.properties;
  const std::string type =
      Property(properties, AMQP_BASIC_TYPE_FLAG, properties.type);
  const std::string event_id =
      Property(properties, AMQP_BASIC_MESSAGE_ID_FLAG, properties.message_id);
  const auto payload = JsonEscape(ToString(envelope.message.body));
  WriteLog("info", "event processed",
           R"(,"event_type":")" + JsonEscape(type) + R"(","event_id":")" +
               JsonEscape(event_id) + R"(","redelivered":)" +
               (envelope.redelivered ? "true" : "false") +
               R"(,"processed_total":)" + std::to_string(processed_total) +
               R"(,"payload":")" + payload + '"');
  return std::cout.good();
}

}  // namespace mini_checkers::worker
