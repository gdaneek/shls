"""Проверки внешнего TLS-входа, стандартного списка IP и прав пользователей."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import unittest
import uuid

from support import compose, request, sql


class Ingress(unittest.TestCase):
    def status(self, *options, url="https://127.0.0.1:8080/"):
        return compose("exec", "-T", "frontend", "curl", "--cacert", "/etc/mini-checkers/ca.crt",
                       "--max-time", "5", "-sS", "-o", "/dev/null", "-w", "%{http_code}", *options, url)

    def test_tls_versions_and_cleartext(self):
        for version in ("1.2", "1.3"):
            with self.subTest(version=version):
                self.assertEqual(self.status("--tlsv" + version, "--tls-max", version), "200")
        self.assertEqual(self.status(url="http://127.0.0.1:8080/api/hello"), "400")

    def test_default_allowlist_on_ui_and_api(self):
        for path in ("/", "/api/hello", "/api/users"):
            url = "https://127.0.0.1:8080" + path
            with self.subTest(path=path):
                self.assertEqual(self.status("--interface", "127.0.0.2", "-H",
                                             "X-Forwarded-For: 127.0.0.1", url=url), "403")
        self.assertEqual(self.status("--interface", "127.0.0.1", url="https://127.0.0.1:8080/api/hello"), "200")

    def test_game_write_needs_account_at_ingress(self):
        self.assertEqual(request("POST", "/games", access="", via_frontend=True)[0], 401)


@unittest.skipUnless(os.environ.get("CHECKERS_ADMIN_TOKEN"), "set CHECKERS_ADMIN_TOKEN for account administration")
class Roles(unittest.TestCase):
    def setUp(self):
        self.admin = os.environ["CHECKERS_ADMIN_TOKEN"]

    def call(self, method, path, key, **kwargs):
        return request(method, path, access=key, **kwargs)

    def new_user(self, role, issuer=None):
        name = "test_" + uuid.uuid4().hex[:20]
        status, _, user = self.call("POST", "/users", issuer or self.admin, body={"username": name, "role": role})
        self.assertEqual(status, 201)
        self.addCleanup(sql, f"DELETE FROM app_users WHERE username='{name}'")
        self.assertEqual((user["username"], user["role"]), (name, role))
        key = user["access_token"]
        self.assertEqual(sql(f"SELECT token_hash FROM app_users WHERE username='{name}'"),
                         hashlib.sha256(key.encode()).hexdigest())
        return name, key

    def test_me_requires_a_valid_key_and_returns_only_the_current_account(self):
        for invalid in ("", "0" * 64):
            status, headers, _ = self.call("GET", "/me", invalid)
            self.assertEqual(status, 401)
            self.assertIn("Bearer", headers["www-authenticate"])
        name, key = self.new_user("registrar")
        status, headers, profile = self.call("GET", "/me", key)
        self.assertEqual(status, 200)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(profile, {"username": name, "role": "registrar", "banned": False})
        sql(f"UPDATE app_users SET role=NULL WHERE username='{name}'")
        self.assertEqual(self.call("GET", "/me", key)[2], {"username": name, "role": None, "banned": False})
        self.assertEqual(self.call("POST", "/games", key)[0], 403)

    def test_only_admin_can_list_accounts(self):
        self.assertEqual(self.call("GET", "/users", "")[0], 401)
        player, player_key = self.new_user("player")
        moderator, moderator_key = self.new_user("moderator")
        registrar, registrar_key = self.new_user("registrar")
        for key in (player_key, moderator_key, registrar_key):
            self.assertEqual(self.call("GET", "/users", key)[0], 403)
        sql(f"UPDATE app_users SET role=NULL WHERE username='{registrar}'")
        self.assertEqual(self.call("GET", "/users", registrar_key)[0], 403)
        self.addCleanup(sql, f"DELETE FROM user_bans WHERE username='{player}'")
        sql(f"INSERT INTO user_bans(username, issued_by, reason) VALUES ('{player}', '{moderator}', 'test')")

        status, headers, users = self.call("GET", "/users", self.admin)
        self.assertEqual(status, 200)
        self.assertEqual(headers["cache-control"], "no-store")
        for user in users:
            self.assertEqual(set(user), {"username", "role", "banned"})
        names = [user["username"] for user in users]
        self.assertEqual(names, sorted(set(names)))
        self.assertIn({"username": player, "role": "player", "banned": True}, users)
        self.assertIn({"username": moderator, "role": "moderator", "banned": False}, users)
        self.assertIn({"username": registrar, "role": None, "banned": False}, users)
        self.assertIn(self.call("GET", "/me", self.admin)[2], users)

    def test_only_players_can_play(self):
        for role in ("admin", "moderator", "registrar"):
            with self.subTest(role=role):
                _, key = self.new_user(role)
                self.assertEqual(self.call("POST", "/games", key)[0], 403)
        body = {"username": "retired_viewer", "role": "viewer"}
        self.assertEqual(self.call("POST", "/users", self.admin, body=body)[0], 400)

    def test_registrar_can_only_register_players(self):
        registrar, key = self.new_user("registrar")
        name, player_key = self.new_user("player", issuer=key)
        body = {"username": name, "role": "player"}
        self.assertEqual(self.call("POST", "/users", key, body=body)[0], 409)
        self.assertEqual(sql(f"SELECT token_hash FROM app_users WHERE username='{name}'"),
                         hashlib.sha256(player_key.encode()).hexdigest())
        for role in ("moderator", "admin", "registrar"):
            self.assertEqual(self.call("POST", "/users", key, body={"username": name, "role": role})[0], 403)
        self.assertEqual(self.call("PATCH", f"/users/{name}", key, body={"role": "admin"})[0], 403)
        self.assertEqual(self.call("PATCH", f"/users/{registrar}", self.admin, body={"role": "player"})[0], 200)
        self.assertEqual(self.call("POST", "/users", key, body=body)[0], 403)

    def test_role_changes_apply_to_existing_keys(self):
        name, key = self.new_user("moderator")
        _, opponent_key = self.new_user("player")
        target = f"/users/{name}"
        self.assertEqual(self.call("POST", "/users", self.admin, body={"username": name, "role": "player"})[0], 409)
        self.assertEqual(self.call("POST", "/games", "")[0], 401)
        self.assertEqual(self.call("POST", "/games", "0" * 64)[0], 401)
        self.assertEqual(self.call("POST", "/games", key)[0], 403)
        self.assertEqual(self.call("PATCH", target, key, body={"role": "admin"})[0], 403)
        self.assertEqual(self.call("PATCH", target, self.admin, body={"role": "invalid"})[0], 400)
        self.assertEqual(self.call("PATCH", target, self.admin, body={"role": "player"})[0], 200)
        status, _, game = self.call("POST", "/games", key)
        self.assertEqual(status, 201)
        self.addCleanup(sql, f"DELETE FROM games WHERE id='{game['game_id']}'")
        path = "/games/" + game["game_id"]
        self.assertEqual(self.call("POST", path + "/finish", key)[0], 401)
        change = {"role": "moderator"}
        self.assertEqual(self.call("PATCH", target, self.admin, body=change)[0], 409)
        self.assertEqual(self.call("POST", path + "/join", opponent_key)[0], 200)
        self.assertEqual(self.call("PATCH", target, self.admin, body=change)[0], 409)
        self.assertEqual(self.call("POST", path + "/finish", self.admin, token=game["player_token"])[0], 403)
        self.assertEqual(self.call("POST", path + "/finish", key, token=game["player_token"])[0], 200)
        self.assertEqual(self.call("PATCH", target, self.admin, body=change)[0], 200)
        self.assertEqual(self.call("GET", path, key)[0], 200)
        for operation in ("join", "moves", "finish"):
            self.assertEqual(self.call("POST", path + "/" + operation, key, token=game["player_token"])[0], 403)

    def test_expired_ban_restores_play_without_changing_key(self):
        name, key = self.new_user("player")
        moderator, _ = self.new_user("moderator")
        self.addCleanup(sql, f"DELETE FROM user_bans WHERE username='{name}'")
        sql(f"INSERT INTO user_bans(username, issued_by, reason) VALUES ('{name}', '{moderator}', 'test')")
        status, _, profile = self.call("GET", "/me", key)
        self.assertEqual(status, 200)
        self.assertEqual(profile, {"username": name, "role": "player", "banned": True})
        self.assertEqual(self.call("POST", "/games", key)[0], 403)
        self.assertEqual(self.call("PATCH", f"/users/{name}", self.admin, body={"role": "moderator"})[0], 409)
        sql("UPDATE user_bans SET created_at = now() - interval '720 hours', expires_at = now() "
            f"WHERE username='{name}'")
        self.assertIs(self.call("GET", "/me", key)[2]["banned"], False)
        status, _, game = self.call("POST", "/games", key)
        self.assertEqual(status, 201)
        self.addCleanup(sql, f"DELETE FROM games WHERE id='{game['game_id']}'")

    def test_concurrent_admin_demotion(self):
        a, a_key = self.new_user("admin")
        b, b_key = self.new_user("admin")
        def demote(name, key):
            return self.call("PATCH", f"/users/{name}", key, body={"role": "moderator"})[0]
        self.assertEqual(demote(a, a_key), 409)
        with ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(demote, b, a_key), pool.submit(demote, a, b_key)]
            self.assertEqual(sorted(result.result() for result in attempts), [200, 403])


if __name__ == "__main__":
    unittest.main(verbosity=2)
