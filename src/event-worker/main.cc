#include <signal.h>

#include <atomic>
#include <cstdio>
#include <ctime>
#include <fstream>
#include <stdexcept>
#include <string_view>

#include "shls/event_worker.h"

namespace {

std::atomic<bool> g_stop{false};
static_assert(std::atomic<bool>::is_always_lock_free);

void HandleStopSignal(int) { g_stop = true; }

}  // namespace

int main(int argc, char** argv) {
  using mini_checkers::worker::kHeartbeatFile;

  if (argc == 2 && std::string_view(argv[1]) == "--healthcheck") {
    std::time_t heartbeat = 0;
    std::ifstream file(kHeartbeatFile);
    file >> heartbeat;
    const auto age = std::time(nullptr) - heartbeat;
    return file && age >= 0 && age < 15 ? 0 : 1;
  }
  std::remove(kHeartbeatFile);
  struct sigaction action {};
  action.sa_handler = HandleStopSignal;
  sigaction(SIGTERM, &action, nullptr);
  sigaction(SIGINT, &action, nullptr);

  mini_checkers::RabbitMqConfig config;
  try {
    config = mini_checkers::RabbitMqConfig::FromEnv();
  } catch (const std::runtime_error& error) {
    mini_checkers::worker::Log("error", error.what());
    return 1;
  }

  mini_checkers::worker::RunConsumer(config, g_stop);
  return 0;
}
