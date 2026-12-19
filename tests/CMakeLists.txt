include(GoogleTest)

add_executable(game-rules-test game-api/game_rules_test.cc)
target_link_libraries(game-rules-test PRIVATE game-rules GTest::gtest_main)
enable_project_coverage(game-rules-test)

add_executable(game-api-test game-api/game_api_test.cc game-api/game_state_test.cc)
target_link_libraries(game-api-test PRIVATE game-api-core GTest::gtest_main)
target_compile_definitions(game-api-test PRIVATE SHLS_SCHEMA_PATH="${PROJECT_SOURCE_DIR}/infra/postgres/schema.sql")
enable_project_coverage(game-api-test)

find_package(jsoncpp CONFIG REQUIRED)
add_executable(event-worker-test event-worker/event_worker_test.cc ../src/event-worker/logger.cc)
target_link_libraries(event-worker-test PRIVATE rabbitmq-client JsonCpp::JsonCpp GTest::gtest_main)
enable_project_coverage(event-worker-test)

gtest_discover_tests(game-rules-test DISCOVERY_MODE PRE_TEST)
gtest_discover_tests(game-api-test DISCOVERY_MODE PRE_TEST)
gtest_discover_tests(event-worker-test DISCOVERY_MODE PRE_TEST)

option(ENABLE_API_TESTS "Exercise a running Game API with an isolated PostgreSQL database" OFF)
if(ENABLE_API_TESTS)
  add_executable(game-api-http-test game-api/http_test.cc)
  target_link_libraries(game-api-http-test PRIVATE Drogon::Drogon GTest::gtest_main)
  gtest_discover_tests(game-api-http-test DISCOVERY_MODE PRE_TEST
                       PROPERTIES LABELS integration TIMEOUT 30)
endif()
