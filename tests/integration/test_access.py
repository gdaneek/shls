"""Проверки внешнего TLS-входа, стандартного списка IP и прав пользователей."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import secrets
import unittest

from support import ROOT, public_url, redis, request, run, sql


class Ingress(unittest.TestCase):
    def status(self, *options, path="/", scheme="https", check=True):
        url = public_url().replace("https://", scheme + "://") + path
        ca = os.environ.get("CHECKERS_CA_FILE", ROOT / ".local/tls/ca.crt")
        return run("curl", "--noproxy", "*", "--cacert", ca, "--max-time", "5", "-sS",
                   "-o", "/dev/null", "-w", "%{http_code}", *options, url, check=check)

    def test_tls_versions_and_cleartext(self):
        for version in ("1.2", "1.3"):
            with self.subTest(version=version):
                self.assertEqual(self.status("--tlsv" + version, "--tls-max", version).stdout, "200")
        self.assertEqual(self.status(path="/api/hello", scheme="http").stdout, "400")

    def test_ignore_forwarded_address_on_ui_and_api(self):
        for path in ("/", "/api/hello"):
            with self.subTest(path=path):
                response = self.status("-H", "X-Forwarded-For: 192.0.2.9", path=path)
                self.assertEqual(response.stdout, "200")

    def test_private_proxy_addresses_reject_connections(self):
        # Меняем только адрес назначения TCP. Проверка TLS остаётся для общего IP.
        for ip in ("10.10.1.8", "10.10.1.13"):
            with self.subTest(ip=ip):
                response = self.status("--connect-to", f"::{ip}:", check=False)
                self.assertEqual(response.stdout, "000")
                self.assertIn(response.returncode, (35, 56), response.stderr)

    def test_game_write_needs_account_at_ingress(self):
        self.assertEqual(request("POST", "/games", access="", via_frontend=True)[0], 401)


@unittest.skipUnless(os.environ.get("CHECKERS_ADMIN_TOKEN"), "set CHECKERS_ADMIN_TOKEN for account tests")
class AccountCase(unittest.TestCase):
    admin = os.environ.get("CHECKERS_ADMIN_TOKEN")

    def call(self, method, path, key, expected=200, body=None, token=None):
        status, _, result = request(method, path, token, body, access=key)
        self.assertEqual(status, expected, f"{method} {path}")
        return result

    def account(self, role, issuer=None):
        name = "test_" + secrets.token_hex(8)
        user = self.call("POST", "/users", issuer or self.admin, 201, {"username": name, "role": role})
        self.addCleanup(sql, f"DELETE FROM app_users WHERE username = '{name}'")
        return name, user["access_token"]

    def game(self, white, black=None):
        data = self.call("POST", "/games", white, 201)
        game = data["game_id"]
        self.addCleanup(redis, "DEL", f"game:{game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{game}'")
        if black:
            self.call("POST", f"/games/{game}/join", black)
        return f"/games/{game}", data["player_token"]


class Roles(AccountCase):
    def test_registration_and_private_profiles(self):
        for invalid in ("", "0" * 64):
            status, headers, _ = request("GET", "/me", access=invalid)
            self.assertEqual(status, 401)
            self.assertIn("Bearer", headers["www-authenticate"])
        _, registrar = self.account("registrar")
        name, player = self.account("player", registrar)
        self.call("POST", "/users", registrar, 409, {"username": name, "role": "player"})
        self.call("POST", "/users", registrar, 403, {"username": name, "role": "admin"})
        self.call("PATCH", "/users/" + name, registrar, 403, {"role": "admin"})
        self.assertEqual(sql(f"SELECT token_hash FROM app_users WHERE username = '{name}'"),
                         hashlib.sha256(player.encode()).hexdigest())
        status, headers, profile = request("GET", "/me", access=player)
        self.assertEqual((status, headers["cache-control"]), (200, "no-store"))
        self.assertEqual(profile, {"username": name, "role": "player", "banned": False})
        _, moderator = self.account("moderator")
        for key in (player, moderator, registrar):
            self.call("GET", "/users", key, 403)
        for key in (self.admin, moderator, registrar):
            self.call("POST", "/games", key, 403)
        users = self.call("GET", "/users", self.admin)
        self.assertIn(profile, users)
        self.assertTrue(all(set(user) == set(profile) for user in users))

    def test_side_ownership_and_role_changes_on_existing_keys(self):
        name, white = self.account("player")
        _, black = self.account("player")
        game, token = self.game(white, black)
        self.call("POST", game + "/moves", black, 403, {"from": [5, 0], "to": [4, 1]}, token)
        self.call("POST", game + "/messages", black, 403, {"text": "hello"}, token)
        self.call("POST", game + "/finish", black, 403, token=token)
        change = {"role": "moderator"}
        self.call("PATCH", "/users/" + name, self.admin, 409, change)
        self.call("POST", game + "/finish", white, token=token)
        self.call("PATCH", "/users/" + name, self.admin, 200, change)
        self.call("POST", "/games", white, 403)
        self.assertEqual(self.call("GET", "/me", white)["role"], "moderator")

    def test_concurrent_admin_demotion(self):
        a, a_key = self.account("admin")
        b, b_key = self.account("admin")

        def demote(name, key):
            return request("PATCH", f"/users/{name}", access=key, body={"role": "moderator"})[0]

        self.assertEqual(demote(a, a_key), 409)
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(demote, (a, b), (b_key, a_key)), [200, 403])


if __name__ == "__main__":
    unittest.main(verbosity=2)
