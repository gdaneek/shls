"""Готовность сервисов, HTTPS-вход и опубликованные порты."""

import json
import os
import unittest

from support import (DISRUPTIVE, SERVICES, compose, healthy, inspect, measure_request,
                     queue, redis, request, sql, stopped, wait_for)


class Startup(unittest.TestCase):
    def test_health_and_published_ports(self):
        ports = {"frontend": "8080/tcp", "grafana": "3000/tcp", "graylog": "9000/tcp"}
        for service in (*SERVICES, "haproxy", "frontend-a", "frontend-b", "graylog",
                        "notifications", "prometheus", "grafana"):
            with self.subTest(service=service):
                container = inspect(service)
                self.assertEqual(container["State"]["Health"]["Status"], "healthy")
                published = {k: v for k, v in container["NetworkSettings"]["Ports"].items() if v}
                expected = {ports[service]} if service in ports else set()
                if service == "frontend" and "8443/tcp" in published:
                    expected.add("8443/tcp")  # Optional K3s entry point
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
        self.assertEqual(self.serving_replicas(), {"frontend-a", "frontend-b"})

    @DISRUPTIVE
    def test_replica_recovery(self):
        with stopped("frontend-a"):
            self.assertEqual(self.serving_replicas(), {"frontend-b"})
        wait_for(lambda: healthy("frontend-a"), seconds=30)
        self.assertEqual(self.serving_replicas(), {"frontend-a", "frontend-b"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
