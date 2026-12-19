# Changelog

## Unreleased

### Changed

- The default Compose stack now routes HTTPS requests through the WAF and HAProxy to two Nginx replicas. Game API still runs as a single instance.
- Prometheus, Grafana and Graylog start with the game. Grafana loads the seven-day dashboard with per-replica traffic, and Graylog configures log collection and two alerts.
- Run `infra/init.sh` before upgrading. Keep the existing `.env`, `.local/` and data volumes. For databases created without monitoring, run `infra/postgres/configure-monitoring.sh` after startup.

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
