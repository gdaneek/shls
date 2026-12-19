#include <gtest/gtest.h>
#include <json/json.h>
#include <rabbitmq-c/amqp.h>

#include <iostream>
#include <sstream>
#include <string>

#include "shls/event_worker.h"

using namespace mini_checkers;

TEST(RabbitMq, RetriesEachBrokerBeforeReturningToTheFirst) {
  const RabbitMqConfig config{.host = "rabbitmq,replica-2,replica-3"};
  std::size_t offset = 0;
  for (const auto* expected : {"rabbitmq", "replica-2", "replica-3", "rabbitmq"}) {
    EXPECT_EQ(config.NextHost(offset), expected);
  }
}

class EventLog : public testing::Test {
 protected:
  void SetUp() override { original = std::cout.rdbuf(output.rdbuf()); }
  void TearDown() override { std::cout.rdbuf(original); }

  Json::Value ReadEvent() {
    const std::string line = output.str();
    EXPECT_FALSE(line.empty());
    EXPECT_EQ(line.find('\n'), line.size() - 1);
    Json::Value event;
    output >> event;
    return event;
  }

  amqp_envelope_t envelope{};
  std::stringstream output;
  std::streambuf* original = nullptr;
};

TEST_F(EventLog, RedeliveryWithSpecialCharactersStaysOnOneJsonLine) {
  std::string payload = "ход \"a3-b4\"\n\\\t";
  payload.push_back('\0');
  envelope.message.body = {payload.size(), payload.data()};
  envelope.redelivered = 1;
  auto& properties = envelope.message.properties;
  properties._flags = AMQP_BASIC_MESSAGE_ID_FLAG | AMQP_BASIC_TYPE_FLAG;
  properties.message_id = amqp_cstring_bytes("event-42");
  properties.type = amqp_cstring_bytes("move.made");
  ASSERT_TRUE(worker::LogEvent(envelope, 7));
  const auto event = ReadEvent();
  EXPECT_EQ(event["service"], "event-worker");
  EXPECT_EQ(event["event_type"], "move.made");
  EXPECT_EQ(event["event_id"], "event-42");
  EXPECT_EQ(event["redelivered"], true);
  EXPECT_EQ(event["processed_total"], 7);
  EXPECT_EQ(event["payload"].asString(), payload);
}

TEST_F(EventLog, IgnoresPropertiesWithoutAmqpFlags) {
  envelope.message.body = amqp_cstring_bytes("{}");
  envelope.message.properties.message_id = amqp_cstring_bytes("unused");
  envelope.message.properties.type = amqp_cstring_bytes("unused");
  ASSERT_TRUE(worker::LogEvent(envelope, 1));
  const auto event = ReadEvent();
  EXPECT_EQ(event["event_type"], "");
  EXPECT_EQ(event["event_id"], "");
  EXPECT_EQ(event["redelivered"], false);
}

TEST_F(EventLog, ReportsWriteFailureToTheConsumer) {
  envelope.message.body = amqp_cstring_bytes("{}");
  std::cout.setstate(std::ios::badbit);
  EXPECT_FALSE(worker::LogEvent(envelope, 1));
}
