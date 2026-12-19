"""Готовность сервисов, HTTPS-вход и опубликованные порты."""

import json
import os
import unittest

from support import SERVICES, compose, inspect, measure_request, queue, redis, request, sql


class Startup(unittest.TestCase):
    def test_health_and_published_ports(self):
        for service in SERVICES:
            with self.subTest(service=service):
                container = inspect(service)
                self.assertEqual(container["State"]["Health"]["Status"], "healthy")
                ports = container["NetworkSettings"]["Ports"]
                published = {key: value for key, value in ports.items() if value}
                if service == "frontend":
                    self.assertEqual(list(published), ["8080/tcp"])
                    self.assertEqual([p["HostIp"] for p in published["8080/tcp"]], ["127.0.0.1"])
                else:
                    self.assertFalse(published)

    def test_hello_and_dependencies(self):
        for frontend in (False, True):
            status, _, body = request("GET", "/hello", via_frontend=frontend)
            self.assertEqual((status, body), (200, {"message": "hello-world"}))
        self.assertEqual(sql("SELECT 1"), "1")
        self.assertEqual(redis("PING"), "PONG")
        state = queue()
        self.assertEqual((state["type"], len(state["members"]), len(state["online"])), ("quorum", 3, 3))

    @unittest.skipUnless(os.environ.get("CHECKERS_HOST_TEST") == "1", "set CHECKERS_HOST_TEST=1")
    def test_frontend_from_host(self):
        address = compose("port", "frontend", "8080")
        status, body, _ = measure_request(f"https://{address}/api/hello", timeout=3)
        self.assertEqual((status, json.loads(body)), (200, {"message": "hello-world"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
