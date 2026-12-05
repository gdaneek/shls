"""Проверяет готовность контейнеров, ответы API и frontend, доступность базы, кеша и quorum-очереди.
Проверяет, что на хост опубликован только порт frontend.
Запрос через этот порт с хоста отдельно включается через CHECKERS_HOST_TEST=1.
"""

import json
import os
import unittest
import urllib.request

from support import SERVICES, client_tls, compose, container_id, healthy, primary, queue, redis, run, sql


class Startup(unittest.TestCase):
    def test_all_services_healthy(self):
        for service in SERVICES:
            with self.subTest(service=service):
                self.assertTrue(healthy(service))

    def test_hello_and_frontend(self):
        reply = compose("exec", "-T", "game-api", "curl", "-fsS", "http://127.0.0.1:8000/hello")
        self.assertEqual(json.loads(reply), {"message": "hello-world"})
        for path in ("/", "/api/hello"):
            with self.subTest(path=path):
                compose("exec", "-T", "frontend", "curl", "-fsS", "--cacert", "/etc/mini-checkers/ca.crt",
                        "-o", "/dev/null", "https://127.0.0.1:8080" + path)

    def test_storage_and_broker(self):
        self.assertIn(primary(), {"postgres", "postgres-standby"})
        self.assertEqual(sql("SELECT 1"), "1")
        self.assertEqual(redis("PING"), "PONG")
        compose("exec", "-T", "rabbitmq", "rabbitmq-diagnostics", "-q", "check_port_connectivity", timeout=60)
        state = queue()
        self.assertEqual(state["type"], "quorum")
        self.assertEqual(len(state["members"]), 3)
        self.assertEqual(len(state["online"]), 3)

    def test_only_frontend_port_is_published(self):
        for service in SERVICES:
            if service == "frontend":
                continue
            with self.subTest(service=service):
                self.assertEqual(run("docker", "port", container_id(service)).stdout.strip(), "")
        self.assertTrue(compose("port", "frontend", "8080").startswith("127.0.0.1:"))

    @unittest.skipUnless(os.environ.get("CHECKERS_HOST_TEST") == "1", "set CHECKERS_HOST_TEST=1 to check the published host port")
    def test_frontend_from_host(self):
        address = compose("port", "frontend", "8080")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=client_tls()))
        with opener.open(f"https://{address}/api/hello", timeout=3) as response:
            self.assertEqual(json.load(response), {"message": "hello-world"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
