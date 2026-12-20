#include <gtest/gtest.h>

#include <drogon/HttpAppFramework.h>

#include <algorithm>
#include <chrono>
#include <exception>
#include <functional>
#include <future>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <tuple>
#include <vector>

#include "shls/game_api.h"
#include "shls/event_publisher.h"

using namespace mini_checkers;

class FailingDbClient : public drogon::orm::DbClient {
 public:
  FailingDbClient() { type_ = drogon::orm::ClientType::PostgreSQL; }

  std::string sql;
  std::promise<void> first_query;

  std::shared_ptr<drogon::orm::Transaction> newTransaction(
      const std::function<void(bool)>&) override { return nullptr; }
  void newTransactionAsync(const std::function<void(
      const std::shared_ptr<drogon::orm::Transaction>&)>&) override {}
  bool hasAvailableConnections() const noexcept override { return true; }
  void setTimeout(double) override {}
  void closeAll() override {}

 private:
  void execSql(const char* text, size_t length, size_t,
               std::vector<const char*>&&, std::vector<int>&&, std::vector<int>&&,
               drogon::orm::ResultCallback&&,
               std::function<void(const std::exception_ptr&)>&& error) override {
    if (sql.empty()) {
      sql.assign(text, length);
      first_query.set_value();
    }
    error(std::make_exception_ptr(std::runtime_error("database unavailable")));
  }
};

TEST(GameApi, ValidatesChatLengthAndEncoding) {
  EXPECT_FALSE(ValidMessageText(""));
  EXPECT_FALSE(ValidMessageText(" \n\t\u00a0"));
  EXPECT_FALSE(ValidMessageText("\u2003\u3000\u202f\ufeff"));
  EXPECT_FALSE(ValidMessageText(std::string("t\0x", 3)));
  EXPECT_FALSE(ValidMessageText("\xc0\x80"));
  EXPECT_FALSE(ValidMessageText("x\xe0"));
  EXPECT_FALSE(ValidMessageText("\xed\xa0\x80"));
  std::string message;
  for (int i = 0; i < 150; ++i) message += "я😀";
  EXPECT_TRUE(ValidMessageText(message));
  EXPECT_FALSE(ValidMessageText(message + "a"));
}

TEST(GameApi, RegistersGameRoutes) {
  auto db = std::make_shared<FailingDbClient>();
  GameApi api(db, nullptr, 60);
  api.RegisterRoutes();
  EXPECT_TRUE(db->sql.empty());
  const auto handlers = drogon::app().getHandlersInfo();
  const auto registered = [&handlers](std::string_view path, drogon::HttpMethod method) {
    return std::any_of(handlers.begin(), handlers.end(), [&](const auto& handler) {
      return std::get<0>(handler) == path && std::get<1>(handler) == method;
    });
  };
  EXPECT_TRUE(registered("/games", drogon::Post));
  EXPECT_TRUE(registered("/leaderboard", drogon::Get));
  EXPECT_TRUE(registered("/games/{id}", drogon::Get));
  EXPECT_TRUE(registered("/games/{id}/updates", drogon::Get));
  EXPECT_TRUE(registered("/games/{id}/join", drogon::Post));
  EXPECT_TRUE(registered("/games/{id}/moves", drogon::Get));
  EXPECT_TRUE(registered("/games/{id}/moves", drogon::Post));
  EXPECT_TRUE(registered("/games/{id}/ban", drogon::Post));
  EXPECT_TRUE(registered("/games/{id}/messages", drogon::Post));
  EXPECT_TRUE(registered("/games/{id}/messages", drogon::Get));
  EXPECT_TRUE(registered("/games/{id}/finish", drogon::Post));
  EXPECT_TRUE(registered("/me", drogon::Get));
  EXPECT_TRUE(registered("/users", drogon::Get));
  EXPECT_TRUE(registered("/users", drogon::Post));
  EXPECT_TRUE(registered("/users/{username}", drogon::Patch));
  EXPECT_TRUE(registered("/bans", drogon::Get));
  EXPECT_TRUE(registered("/bans", drogon::Post));
  EXPECT_TRUE(registered("/bans/{id}", drogon::Patch));
}

TEST(EventPublisher, ReadsOutboxAndStopsWhenDatabaseFails) {
  auto db = std::make_shared<FailingDbClient>();
  auto query = db->first_query.get_future();
  {
    EventPublisher publisher({.host = "rabbitmq", .queue = "events"}, db, nullptr);
    publisher.Start();
    EXPECT_EQ(query.wait_for(std::chrono::seconds(5)), std::future_status::ready);
  }
  EXPECT_NE(db->sql.find("FROM outbox_events"), std::string::npos);
}
