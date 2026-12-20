"""Готовность сервисов, HTTPS-вход и опубликованные порты."""

import json
import os
import unittest

from support import (DISRUPTIVE, SERVICES, compose, inspect, joined_game, kubectl, public_url, ready_uids, ROOT, run,
                     queue, ready_api_uids, redis, request, sql, wait_for, worker_events)


class Startup(unittest.TestCase):
    def test_api_database_role(self):
        init = inspect("postgres-init")["State"]
        self.assertEqual((init["Status"], init["ExitCode"]), ("exited", 0))
        roles = sql("SELECT DISTINCT usename, rolsuper FROM pg_stat_activity "
                    "JOIN pg_roles ON rolname = usename WHERE application_name = 'game-api'")
        self.assertEqual(roles, "mini_checkers_api|f")

    def test_redis_permissions(self):
        self.assertIn("NOAUTH", compose("exec", "-T", "redis", "redis-cli", "PING"))
        self.assertIn("redis_version:", redis("INFO", "server", user="exporter"))
        for user, args in (
            ("api", ("GET", "unrelated")),
            ("api", ("INFO",)),
            ("exporter", ("GET", "game:acl-probe")),
            ("exporter", ("SET", "game:acl-probe", "x", "EX", 1)),
            ("maintenance", ("GET", "game:acl-probe")),
            ("maintenance", ("UNLINK", "test:postgres-failover:acl-probe")),
        ):
            with self.subTest(user=user, command=args[0]):
                self.assertIn("NOPERM", redis(*args, user=user))

    def test_startup_dependencies(self):
        for node in ("postgres", "postgres-standby"):
            config = compose("config", "--format", "json", env={"POSTGRES_PRIMARY_HOST": node})
            services = json.loads(config)["services"]
            api = services["k3s"]
            self.assertNotIn("POSTGRES_HOST", api["environment"])
            self.assertEqual(api["post_start"][0]["command"][-1], node)
            for name in ("prometheus", "grafana", node):
                self.assertFalse(services[name].get("depends_on"), name)
            self.assertEqual(set(api["depends_on"]), {"postgres-init", "rabbitmq-init"})
            self.assertEqual(api["depends_on"]["postgres-init"]["condition"], "service_completed_successfully")
            init = services["postgres-init"]
            self.assertEqual(init["environment"]["PGHOST"], node)
            self.assertEqual(set(init["depends_on"]), {node})

    def test_health_and_published_ports(self):
        ports = {"grafana": "3000/tcp", "graylog": "9000/tcp"}
        for service in (*SERVICES, "haproxy", "haproxy-backup", "keepalived", "keepalived-backup",
                        "k3s", "k3s-a", "k3s-b", "graylog",
                        "notifications", "prometheus", "grafana"):
            with self.subTest(service=service):
                container = inspect(service)
                self.assertEqual(container["State"]["Health"]["Status"], "healthy")
                published = {k: v for k, v in container["NetworkSettings"]["Ports"].items() if v}
                expected = {ports[service]} if service in ports else set()
                self.assertEqual(set(published), expected)
                for endpoints in published.values():
                    self.assertEqual([p["HostIp"] for p in endpoints], ["127.0.0.1"])

    def test_hello_and_dependencies(self):
        for frontend in (False, True):
            status, _, body = request("GET", "/hello", via_frontend=frontend)
            self.assertEqual((status, body), (200, {"message": "hello-world"}))
        self.assertEqual(sql("SELECT 1"), "1")
        self.assertEqual(redis("PING", user="maintenance"), "PONG")
        state = queue()
        self.assertEqual((state["type"], len(state["members"]), len(state["online"])), ("quorum", 3, 3))

    def test_api_pods(self):
        self.assertEqual(set(ready_api_uids()), {"game-api-0", "game-api-1"})

        for app in ("game-api", "event-worker", "frontend"):
            self.assertEqual(len(ready_uids(app)), 2)
            nodes = kubectl("get", "pods", "-l", f"app={app}", "-o", "jsonpath={.items[*].spec.nodeName}")
            self.assertCountEqual(nodes.split(), ["checkers-a", "checkers-b"])

    @unittest.skipUnless(os.environ.get("CHECKERS_HOST_TEST") == "1", "set CHECKERS_HOST_TEST=1")
    def test_frontend_from_host(self):
        replicas = set()
        for _ in range(4):
            status, headers, body = request("GET", "/hello", via_frontend=True)
            self.assertEqual((status, body), (200, {"message": "hello-world"}))
            self.assertIn(headers["x-api-pod"], {"game-api-0", "game-api-1"})
            replicas.add(headers["x-frontend-pod"])
        self.assertEqual(replicas, set(ready_uids("frontend")))

    @DISRUPTIVE
    def test_replica_recovery(self):
        def scale(count):
            kubectl("scale", "statefulset/game-api", f"--replicas={count}")
            wait_for(lambda: len(ready_api_uids()) == count, seconds=60)

        game, white, _ = joined_game()
        try:
            scale(1)
            status, headers, state = request("POST", f"/games/{game}/moves", white,
                                             {"from": [5, 0], "to": [4, 1]}, via_frontend=True)
            self.assertEqual((status, headers["x-api-pod"], state["version"]), (200, "game-api-0", 3))
            wait_for(lambda: worker_events(game, "move.made"))
            # A 200 with an empty NDJSON stream would leave spectators on the old board.
            stream = run("curl", "-fsSN", "--noproxy", "*", "--max-time", "6",
                         "--cacert", ROOT / ".local/tls/ca.crt",
                         f"{public_url()}/api/games/{game}/updates", check=False)
            self.assertEqual(json.loads(stream.stdout.splitlines()[0])["version"], 3)
        finally:
            scale(2)
        self.assertEqual(request("GET", f"/games/{game}", pod="game-api-1")[2]["version"], 3)
        self.assertEqual(sql(f"SELECT count(*) FROM moves WHERE game_id = '{game}'"), "1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
