# Changelog

## Unreleased

### Added

- Prometheus collects metrics from Graylog, MongoDB and OpenSearch. Grafana shows pending Graylog journal entries, MongoDB connections and OpenSearch JVM heap usage.

### Fixed

- Both frontend pods now return HTTP 503 when Redis cannot confirm the shared WAF quota. Separate per-pod limits could previously double the number of requests allowed during an outage.

## 3.3.1

### Changed

- Both frontend pods share a limit of 10 requests per IP in a rolling 60-second window. The default load test now makes eight reads, leaving two requests to create and finish a game.

## 3.3.0

### Changed

- The game and admin panel now share `https://10.10.1.20:8000/`. Keepalived moves the address between two HAProxy instances if the active proxy fails.
- Two K3s workers each run Nginx, Game API and Event Worker. One worker can continue serving games while the other is offline.
- Prometheus monitors both proxies and both web and API replicas. Fluent Bit forwards logs from both workers to Graylog. Docker buffers startup logs while the collector connects.
- Compose sets CPU and memory limits. Run `infra/balancing/build-api.sh --deploy` to roll out application updates on both workers.

### Added

- A PostgreSQL supervisor can isolate a failed primary, promote a ready standby and redirect database connections without restarting Game API. [Rejoining the former primary](docs/guide/architecture/reliability.md) remains a manual step.
- Set `BACKUP_COPY_MOUNT` to save a verified second copy of each PostgreSQL dump on a mounted filesystem. The original archive is retained if copying fails.

### Security

- Nginx, Game API, Grafana and Graylog use separate TLS keys. Nginx and Prometheus verify the Game API certificate.
- Game API uses a restricted PostgreSQL role. RabbitMQ publishers and consumers have separate accounts. Startup jobs prepare the database and event queue before the application starts.
- Redis requires authentication and separates cache, WAF, monitoring and maintenance permissions. Both Nginx pods share one rolling request limit per IP. Each enforces its own limit while Redis is unavailable.
- Kubernetes network policies isolate application pods. The bridge firewall covers the cluster and Graylog networks. On systemd hosts, `infra/firewall/firewall.sh apply` configures the rules to load before Docker.

### Fixed

- API replicas coordinate outbox delivery. Unroutable events remain available for retry, and the winning move is queued before the game result.
- Game API rejects cached snapshots from a previous PostgreSQL timeline after failover.

### Upgrading from 3.2.0

Finish active games before switching addresses. Browser sessions are tied to the old address.
Back up PostgreSQL and run `docker compose down` with the 3.2.0 configuration.
Keep `.env`, `.local/` and the named volumes. Follow the [startup guide](docs/guide/development/setup.md)
to prepare credentials and images, apply the new firewall rules and start the stack.
Sign in at the new address with your existing account key.

## 3.2.0

### Changed

- The game now uses one HTTPS entry point on port 8000. The WAF forwards requests to HAProxy, which alternates between two Nginx pods on a single K3s node. Both pods use the same Game API.
- Prometheus, Grafana and Graylog start with the game. The dashboard shows traffic per pod. Graylog collects pod logs and configures alerts for gateway failures and rate limiting.
- `infra/init.sh` prepares local credentials, certificates and container images. Docker Compose runs the K3s node in privileged mode. Both Nginx pods run as an unprivileged user.

### Fixed

- Startup now waits for both pods to be ready and reachable through HAProxy before reporting success.

### Removed

- The separate load-balancing stack and port 18080. The load test now uses the same URL as the browser.

### Upgrading from 3.1.0

- If the optional K3s stack is running, stop it before switching versions to free its network address. Keep `.env`, `.local/` and your data volumes.
- Follow the [startup guide](docs/guide/development/setup.md) to prepare images and apply the updated firewall rules. For databases created without monitoring, run `infra/postgres/configure-monitoring.sh` after startup.

## 3.1.0

### Added

- Move-by-move replay with a shortcut back to the live position.
- Shareable game links that spectators can open directly or paste into the lobby.
- C++ HTTP tests for account permissions, move history and bans using a temporary PostgreSQL database in CI.

### Changed

- A lighter board and simpler game and replay panels. Board settings and the leaderboard are now in the header.
- Expanded C++ tests for captures, promotion, game state and event processing. Consolidated overlapping Python integration checks.

### Fixed

- Clicking the Mini Checkers logo now returns to the lobby. Reopening a game link restores the player's seat when the tab still has its key.
- Corrected the first-run instructions for HTTPS, administrator setup and player sign-in. Updated the API and deployment guides.

## 3.0.0

### Added

- A separate administration page for managing accounts and reviewing bans.
- Registrars can create player accounts. Moderators can suspend players from the game board.
- Game chat with message history and public moderation notices.
- Administrators can lift bans or set a temporary or permanent ban. Pending bans expire after 30 days without review.
- Banning a player ends all their open games and awards each opponent a win.

### Changed

- Only accounts with the `player` role can play. Finish any games played as an administrator before upgrading.
- The board and chat now share a single stream that updates every three seconds.
- The WAF request limit increased from 10 to 20 requests per minute per IP address.
- The Grafana dashboard shows game activity for the selected period and defaults to the last seven days.

### Removed

- The `viewer` role. Existing viewer accounts are kept without a role. Anyone can still watch a game without signing in.

### Fixed

- Concurrent reads could restore outdated chat messages and game results in Redis.
- Duplicate update requests could trigger multiple rate limit warnings.

## 2.1.0

### Added

- Player names on the board and a leaderboard showing the ten players with the most wins against other accounts.

### Changed

- Each side in a new game belongs to the account that joined it. Side tokens for older games remain valid.
- The desktop layout now separates game setup from the board and move controls.
- Game rules, storage and event processing now use separate C++ modules. The API and worker share RabbitMQ connection settings.

## 2.0.0

### Added

- Prometheus and Grafana for infrastructure metrics and Game API counters covering game creation, moves, and reads from Redis or PostgreSQL.
- Centralized logs in Graylog, with alerts for gateway failures (HTTP 502/504) and warnings when the WAF rate limit is reached (HTTP 429).

### Fixed

- PostgreSQL recovery archives are copied directly from the stopped database container to keep their contents out of service logs.

## 1.2.1

### Changed

- The browser keeps the delay after an HTTP 429 response in page memory. Reloading the page clears the client timer. The server continues to enforce the rate limit.

## 1.2.0

### Added

- User accounts with administrator, player, and spectator roles. Players can enter their account key in the browser.
- HTTPS and IP access controls on both entry points, with tools to issue, rotate, and revoke local certificates.
- WAF rules that limit each client IP to 10 requests per minute, restrict HTTP methods, and check request content types.

## 1.1.0

### Added

- An optional K3s setup with HAProxy distributing requests between two frontend pods.
- A load test that reports how many requests each pod served and checks the responses.

## 1.0.0

### Added

- Two-player browser checkers with captures, kings, automatic updates, and spectator mode.
- C++20 REST API with player tokens, PostgreSQL storage, and Redis caching.
- Asynchronous game events with a transactional outbox and a three-node RabbitMQ cluster.
- Docker Compose deployment, network segmentation, and nftables firewall rules.
- PostgreSQL replication, manual failover, and scheduled backups with restore tools.
- Automated tests, CI, architecture and generated C++ API documentation on GitHub Pages, and MIT license.
