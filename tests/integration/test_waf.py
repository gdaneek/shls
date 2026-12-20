"""Проверяет правила публичного WAF на отдельной сети Docker с тестовым HTTP-сервером."""

from concurrent.futures import ThreadPoolExecutor
from email.parser import Parser
from pathlib import Path
import tempfile
import time
import unittest
import uuid

from support import ROOT, run


class Waf(unittest.TestCase):
    @classmethod
    def compose(cls, *args):
        return run("docker", "compose", "-p", cls.project, "-f", str(Path(__file__).with_name("waf") / "compose.yaml"),
                   *args, env={"WAF_TEST_TLS": cls.tls}, timeout=60).stdout

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.tls = directory.name
        cls.project = "checkers-waf-" + uuid.uuid4().hex[:12]
        run(str(ROOT / "infra/tls/pki.sh"), "init", env={"TLS_DIR": cls.tls})
        cls.addClassCleanup(cls.compose, "down", "--volumes")
        try:
            cls.compose("up", "-d", "--pull", "never", "--wait", "--wait-timeout", "25")
        except RuntimeError as error:
            raise RuntimeError(f"{error}\n{cls.compose('logs', '--tail', '15')}") from error

    def request(self, ip, path, *, node=1, method="GET", media_type=None, forwarded=None, data=None):
        args = ["--cacert", "/etc/mini-checkers/ca.crt", "--interface", ip, "-sS", "--max-time", "5",
                "-D", "-", "-o", "/dev/null", "-X", method]
        if media_type is not None:
            args += ["-H", "Content-Type: " + media_type]
        if forwarded:
            args += ["-H", "X-Forwarded-For: " + forwarded]
        if data is not None:
            args += ["--data-binary", data]
        raw = self.compose("exec", "-T", "--index", str(node), "frontend", "curl", *args,
                           f"https://127.0.0.1:8080{path}")
        status_line, headers = raw.split("\n", 1)
        return int(status_line.split()[1]), Parser().parsestr(headers)

    def assert_blocked(self, response, status):
        actual, headers = response
        self.assertEqual(actual, status)
        self.assertIsNone(headers["X-Test-Origin"])
        if status == 429:
            self.assertIn(int(headers["Retry-After"]), range(1, 61))

    def assert_proxied(self, response):
        status, headers = response
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Test-Origin"], "game-api")
        self.assertEqual(headers["X-Test-Origin-Transport"], "https")

    def test_only_api_calls_reach_the_origin(self):
        ip = "127.0.0.3"
        for path in ("/", "/admin", "/style.css", "/app.js"):
            with self.subTest(path=path):
                status, headers = self.request(ip, path)
                self.assertEqual(status, 200)
                self.assertIsNone(headers["X-Test-Origin"])
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assert_blocked(self.request(ip, "/games"), 404)
        for path in ("/hello", "/api/hello", "/api/games"):
            self.assert_proxied(self.request(ip, path))

    def test_methods(self):
        self.assert_blocked(self.request("127.0.0.2", "/hello", method="OPTIONS"), 405)
        self.assert_proxied(self.request("127.0.0.2", "/hello"))
        self.assert_proxied(self.request("127.0.0.2", "/api/games", method="POST"))

    def test_json_routes(self):
        game = "00000000-0000-4000-8000-000000000001"
        for index, (method, path) in enumerate((
                ("POST", "/api/users"), ("PATCH", "/api/users/alice"),
                ("POST", f"/api/games/{game}/moves"), ("POST", f"/api/games/{game}/messages"),
                ("POST", f"/api/games/{game}/ban"), ("POST", "/api/bans"), ("PATCH", "/api/bans/1"))):
            ip = f"127.0.0.{10 + index}"
            with self.subTest(method=method, path=path):
                for media_type in ("text/plain", ""):
                    self.assert_blocked(self.request(ip, path, method=method, data="{}",
                                                     media_type=media_type), 415)
                self.assert_proxied(self.request(ip, path, method=method, data="{}",
                                                 media_type="application/json; charset=utf-8"))

    def test_shared_rolling_window(self):
        ip = "127.0.0.20"
        for path in ("/", "/style.css", "/app.js", "/hello", "/api/hello"):
            self.assertEqual(self.request(ip, path)[0], 200)
        first_batch_expires = time.monotonic() + 60.5
        time.sleep(8)
        for _ in range(5):
            self.assert_proxied(self.request(ip, "/api/hello"))
        self.assert_blocked(self.request(ip, "/", forwarded="127.0.0.21"), 429)
        self.assert_proxied(self.request("127.0.0.21", "/hello"))

        # Only the first five slots expire. The other five are still occupied.
        time.sleep(max(0, first_batch_expires - time.monotonic()))
        for _ in range(5):
            self.assert_proxied(self.request(ip, "/hello"))
        self.assert_blocked(self.request(ip, "/hello"), 429)

    def test_simultaneous_requests_across_frontends(self):
        with ThreadPoolExecutor(max_workers=4) as clients:
            requests = [clients.submit(self.request, "127.0.0.30", "/hello", node=1 + i % 2) for i in range(12)]
        statuses = [request.result()[0] for request in requests]
        self.assertCountEqual(statuses, [200] * 10 + [429] * 2)

    def redis(self, user, *args):
        return self.compose("exec", "-T", "-e", f"REDISCLI_AUTH=test-{user}", "redis",
                            "redis-cli", "--user", user, *args).strip()

    def test_redis_acl(self):
        self.assertIn("NOPERM", self.redis("waf", "zcard", "game:test"))
        self.assertIn("NOPERM", self.redis("api", "del", "waf:test"))
        self.assertIn("NOPERM", self.redis("waf", "eval", "return redis.call('ZCARD', KEYS[1])", "1", "game:test"))

    def test_redis_outage_and_recovery(self):
        ip = "127.0.0.40"
        for i in range(10):
            self.assert_proxied(self.request(ip, "/hello", node=1 + i % 2))
        self.compose("pause", "redis")
        try:
            for node in (1, 2):
                self.assert_blocked(self.request(ip, "/hello", node=node), 503)
                self.assert_blocked(self.request("127.0.0.41", "/", node=node), 503)
        finally:
            self.compose("unpause", "redis")
        for node in (1, 2):
            self.assert_blocked(self.request(ip, "/hello", node=node), 429)
            self.assert_proxied(self.request("127.0.0.41", "/hello", node=node))
        self.assertEqual(self.redis("waf", "zcard", "waf:" + ip), "10")


if __name__ == "__main__":
    unittest.main(verbosity=2)
