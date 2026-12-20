"""Готовность сервисов, HTTPS-вход и опубликованные порты."""

import json
import os
import unittest

from support import (DISRUPTIVE, SERVICES, compose, inspect, measure_request,
                     queue, redis, request, sql, wait_for)


class Startup(unittest.TestCase):
    def test_api_database_role(self):
        init = inspect("postgres-init")["State"]
        self.assertEqual((init["Status"], init["ExitCode"]), ("exited", 0))
        roles = sql("SELECT DISTINCT usename, rolsuper FROM pg_stat_activity "
                    "JOIN pg_roles ON rolname = usename WHERE application_name = 'game-api'")
        self.assertEqual(roles, "mini_checkers_api|f")

    def test_startup_dependencies(self):
        for node in ("postgres", "postgres-standby"):
            config = compose("config", "--format", "json", env={"POSTGRES_PRIMARY_HOST": node})
            services = json.loads(config)["services"]
            api = services["game-api"]
            self.assertEqual(api["environment"]["POSTGRES_HOST"], node)
            redis_ip = services["redis"]["networks"]["data"]["ipv4_address"]
            self.assertEqual(api["environment"]["REDIS_HOST"], redis_ip)
            for name in ("prometheus", "grafana", node):
                self.assertFalse(services[name].get("depends_on"), name)
            self.assertEqual(set(api["depends_on"]), {"postgres-init"})
            self.assertEqual(api["depends_on"]["postgres-init"]["condition"], "service_completed_successfully")
            init = services["postgres-init"]
            self.assertEqual(init["environment"]["PGHOST"], node)
            self.assertEqual(set(init["depends_on"]), {node})

    def test_health_and_published_ports(self):
        ports = {"frontend": "8080/tcp", "grafana": "3000/tcp", "graylog": "9000/tcp"}
        for service in (*SERVICES, "haproxy", "k3s", "graylog",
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
        self.assertEqual(redis("PING"), "PONG")
        state = queue()
        self.assertEqual((state["type"], len(state["members"]), len(state["online"])), ("quorum", 3, 3))

    def test_frontend_pods(self):
        pods = json.loads(compose("exec", "-T", "k3s", "kubectl", "get", "pods",
                                  "-l", "app=frontend", "-o", "json"))["items"]
        self.assertCountEqual([p["metadata"]["name"] for p in pods], ["frontend-0", "frontend-1"])
        for pod in pods:
            self.assertTrue(pod["status"]["containerStatuses"][0]["ready"])

    def serving_replicas(self):
        address = compose("port", "frontend", "8080")
        replicas = set()
        for _ in range(4):
            status, body, replica = measure_request(f"https://{address}/api/hello", timeout=3)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {"message": "hello-world"})
            replicas.add(replica)
        return replicas

    @unittest.skipUnless(os.environ.get("CHECKERS_HOST_TEST") == "1", "set CHECKERS_HOST_TEST=1")
    def test_frontend_from_host(self):
        self.assertEqual(self.serving_replicas(), {"frontend-0", "frontend-1"})

    @DISRUPTIVE
    def test_replica_recovery(self):
        def scale(count):
            compose("exec", "-T", "k3s", "kubectl", "scale", "statefulset/frontend", f"--replicas={count}")
            # HAProxy checks the pod independently of Kubernetes readiness.
            state = "UP" if count == 2 else "DOWN"
            metric = 'haproxy_server_status{proxy="replicas",server="frontend-1",state="' + state + '"} 1'
            wait_for(lambda: metric in compose(
                "exec", "-T", "prometheus", "wget", "-qO-", "http://10.10.1.8:8405/metrics"
            ).splitlines(), seconds=60)

        try:
            scale(1)
            self.assertEqual(self.serving_replicas(), {"frontend-0"})
        finally:
            scale(2)
        self.assertEqual(self.serving_replicas(), {"frontend-0", "frontend-1"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
