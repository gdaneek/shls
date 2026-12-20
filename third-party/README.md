# Build dependencies

The root build requires CMake 3.25+, Git, a C++20 compiler, and a native build
tool such as Make or Ninja. Dependency CMake files live in this directory;
downloaded sources and build artifacts stay in the build directory.

FetchContent downloads these dependencies at pinned commits:

| Dependency | Version | Target for consumers |
| --- | --- | --- |
| Drogon (including its pinned Trantor submodule) | 1.9.11 | `Drogon::Drogon` |
| rabbitmq-c | 0.15.0 | `rabbitmq::rabbitmq-static` |
| GoogleTest (only with `BUILD_TESTING=ON`) | 1.17.0 | `GTest::gtest_main` |

Drogon is built with PostgreSQL and Redis support. Unused database backends,
dependency tests, examples, and command-line tools are disabled. The main
libraries are built statically; system dependencies may still be shared.

Install system development packages before configuring. For Debian/Ubuntu:

```bash
sudo apt-get install build-essential cmake git libssl-dev libpq-dev \
  libhiredis-dev libjsoncpp-dev uuid-dev zlib1g-dev
```

Configure and build from the repository root:

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel 2
ctest --test-dir build --output-on-failure --no-tests=error
```

GoogleTest is enabled by default. Use `-DBUILD_TESTING=OFF` to skip it.
`tests/game-api/` checks game rules, public snapshots,
route registration and publisher behavior during a database failure.
`tests/event-worker/` covers broker rotation, redelivery metadata and log
write failures. CTest runs these checks without a Compose stack.
See [integration checks](../tests/integration/README.md) for tests that
exercise running services.

### Game API with PostgreSQL

Set `-DENABLE_API_TESTS=ON` to build the extra C++ HTTP tests. Run them on
an isolated Linux runner with port 8000 free. On Debian or Ubuntu, install
`postgresql`, `curl` and `openssl` before running the
[HTTP test step in CI](../.github/workflows/ci.yml). It starts a temporary
PostgreSQL cluster with `pg_virtualenv` and prepares `mini_checkers_test` with
`infra/postgres/init-api.sh`. The API and tests connect as `mini_checkers_api`.
The tests check the role's permissions. Redis and RabbitMQ remain unavailable so the
tests can check database reads and events awaiting publication.

Use `ctest --test-dir build -LE integration` for the standalone tests and
`ctest --test-dir build -L integration` inside the temporary environment
for the HTTP tests. Create a fresh database for each run. The tests create
accounts, games and bans. Stop the API with SIGTERM and wait for it to
exit before collecting coverage.

### Offline builds

The first configuration needs network access. For offline builds, prepopulate
sources and pass standard FetchContent overrides, for example
`-DFETCHCONTENT_SOURCE_DIR_DROGON=/path/to/drogon` (including its Trantor
submodule), `-DFETCHCONTENT_SOURCE_DIR_RABBITMQ_C=/path/to/rabbitmq-c`, and
`-DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=/path/to/googletest` when testing is enabled.
