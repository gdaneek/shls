#include <drogon/drogon.h>
#include <drogon/utils/Utilities.h>
#include <netdb.h>
#include <sys/socket.h>
#include <arpa/inet.h>

#include <cstdio>
#include <functional>
#include <string>

#include "shls/environment.h"
#include "shls/event_publisher.h"
#include "shls/game_api.h"

namespace {

// libpq connection string value: quoted, with ' and \ escaped.
std::string PgQuote(const std::string& value) {
  std::string quoted = "'";
  for (char c : value) {
    if (c == '\'' || c == '\\') quoted += '\\';
    quoted += c;
  }
  return quoted + "'";
}

// Drogon's Redis client needs an IP address rather than a host name.
std::string ResolveIpv4(const std::string& host) {
  addrinfo hints{};
  hints.ai_family = AF_INET;
  hints.ai_socktype = SOCK_STREAM;
  addrinfo* result = nullptr;
  if (getaddrinfo(host.c_str(), nullptr, &hints, &result) != 0) return "";
  char ip[INET_ADDRSTRLEN] = {};
  inet_ntop(AF_INET, &reinterpret_cast<sockaddr_in*>(result->ai_addr)->sin_addr,
            ip, sizeof(ip));
  freeaddrinfo(result);
  return ip;
}

}  // namespace

int main() {
  using mini_checkers::Env;
  using mini_checkers::IntEnv;
  using mini_checkers::RequiredEnv;

  // Container logs are read through a pipe; flush every line.
  std::setvbuf(stdout, nullptr, _IOLBF, 0);

  // A pending TCP handshake can outlive a primary switch. Bound kernel
  // retries too: libpq connect_timeout alone does not stop an async poll.
  const std::string pg_connection =
      "host=" + PgQuote(Env("POSTGRES_HOST", "postgres")) +
      " port=" + PgQuote(Env("POSTGRES_PORT", "5432")) +
      " dbname=" + PgQuote(Env("POSTGRES_DB", "mini_checkers")) +
      " user=" + PgQuote(RequiredEnv("POSTGRES_USER")) +
      " password=" + PgQuote(RequiredEnv("POSTGRES_PASSWORD")) +
      " connect_timeout=5 tcp_user_timeout=4000 target_session_attrs=read-write application_name=game-api";
  auto db = drogon::orm::DbClient::newPgClient(pg_connection, 2);
  db->setTimeout(5.0);

  drogon::nosql::RedisClientPtr redis;
  const std::string redis_host = Env("REDIS_HOST", "redis");
  const std::string redis_ip = ResolveIpv4(redis_host);
  if (redis_ip.empty()) {
    LOG_WARN << "cannot resolve Redis host " << redis_host
             << ", the cache is disabled";
  } else {
    redis = drogon::nosql::RedisClient::newRedisClient(
        trantor::InetAddress(redis_ip, IntEnv("REDIS_PORT", 6379)), 2,
        RequiredEnv("REDIS_PASSWORD"), 0, "api");
    redis->setTimeout(1.0);
  }

  mini_checkers::EventPublisher publisher(
      mini_checkers::RabbitMqConfig::FromEnv(), db, redis);

  mini_checkers::GameApi api(db, redis,
                             IntEnv("CACHE_TTL_SECONDS", 60));
  publisher.Start();
  api.RegisterRoutes();
  const auto pod = Env("POD_NAME", "");
  if (!pod.empty()) {
    drogon::app().registerPreSendingAdvice(
        [pod](const drogon::HttpRequestPtr&, const drogon::HttpResponsePtr& response) {
          response->addHeader("X-API-Pod", pod);
        });
  }
  const auto prometheus_ip = Env("PROMETHEUS_IP", "");
  if (!prometheus_ip.empty()) api.RegisterMetrics(prometheus_ip);

  drogon::app().registerHandler(
      "/health/live",
      [](drogon::HttpRequestPtr) -> drogon::Task<drogon::HttpResponsePtr> {
        Json::Value body;
        body["status"] = "alive";
        co_return drogon::HttpResponse::newHttpJsonResponse(body);
      }, {drogon::Get});
  drogon::app().registerHandler(
      "/health/ready",
      [db](drogon::HttpRequestPtr) -> drogon::Task<drogon::HttpResponsePtr> {
        Json::Value body;
        bool ready = false;
        try {
          const auto result = co_await db->execSqlCoro(
              "SELECT NOT pg_is_in_recovery() AND current_setting('transaction_read_only') = 'off' "
              "AND to_regclass('public.outbox_events') IS NOT NULL AS writable");
          ready = result[0]["writable"].as<bool>();
        } catch (const drogon::orm::DrogonDbException&) {
        }
        // Redis is disposable; RabbitMQ can be down while outbox rows wait.
        body["status"] = ready ? "ready" : "not_ready";
        auto response = drogon::HttpResponse::newHttpJsonResponse(body);
        response->setStatusCode(ready ? drogon::k200OK
                                      : drogon::k503ServiceUnavailable);
        co_return response;
      }, {drogon::Get});

  drogon::app().registerHandler(
      "/hello",
      [](const drogon::HttpRequestPtr&,
         std::function<void(const drogon::HttpResponsePtr&)>&& callback) {
        Json::Value body;
        body["message"] = "hello-world";
        callback(drogon::HttpResponse::newHttpJsonResponse(body));
      },
      {drogon::Get});

  const auto tls = Env("API_TLS_DIR", "");
  if (tls.empty()) {
    // Local HTTP tests run in the same network namespace.
    drogon::app().addListener("127.0.0.1", 8000);
  } else {
    if (!drogon::utils::supportsTls()) {
      LOG_ERROR << "Game API requires TLS support";
      return 1;
    }
    drogon::app().addListener("0.0.0.0", 8000, true, tls + "/server.crt",
                              tls + "/server.key");
  }

  LOG_INFO << "Game API starting";
  drogon::app()
      .setLogLevel(trantor::Logger::kInfo)
      .setThreadNum(2)
      // A 300-character chat message may use two JSON escapes per code point.
      .setClientMaxBodySize(4096)
      // Drogon creates its upload directories at startup; the container
      // root filesystem is read-only, so keep them on the /tmp tmpfs.
      .setUploadPath("/tmp/game-api-uploads")
      .run();
  return 0;
}
