"""Бан применяется ко всем открытым партиям одного аккаунта."""

from concurrent.futures import ThreadPoolExecutor
import os
import secrets
import unittest

from support import redis, request, seed_position, sql, wait_for, worker_events

REPORT = {"side": "white", "reason": "Оскорбление соперника"}
MOVE = {"from": [5, 0], "to": [4, 1]}


@unittest.skipUnless(os.environ.get("CHECKERS_ADMIN_TOKEN"), "set CHECKERS_ADMIN_TOKEN for moderation")
class BanCase(unittest.TestCase):
    def setUp(self):
        self.admin = os.environ["CHECKERS_ADMIN_TOKEN"]
        self.accounts = []
        self.addCleanup(self.remove_accounts)
        self.judge, self.moderator = self.account("moderator")
        self.opponent, self.black = self.account("player")
        self.name, self.white = self.account("player")
        self.addCleanup(sql, f"DELETE FROM user_bans WHERE username = '{self.name}'")

    def remove_accounts(self):
        if self.accounts:
            sql("DELETE FROM app_users WHERE username IN (" + ",".join(self.accounts) + ")")

    def account(self, role):
        name = "ban_" + secrets.token_hex(8)
        user = self.call("POST", "/users", self.admin, 201, {"username": name, "role": role})
        self.accounts.append(f"'{name}'")
        return name, user["access_token"]

    def call(self, method, path, access=None, expected=200, body=None, token=None):
        status, _, result = request(method, path, token, body, access=access)
        self.assertEqual(status, expected, f"{method} {path}")
        return result

    def game(self, white, black=None):
        data = self.call("POST", "/games", white, 201)
        game = data["game_id"]
        self.addCleanup(redis, "DEL", f"game:{game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{game}'")
        if black:
            self.call("POST", f"/games/{game}/join", black)
        return f"/games/{game}", data["player_token"]

    def expire(self, ban_id):
        sql("UPDATE user_bans SET created_at = created_at - interval '31 days', "
            f"expires_at = expires_at - interval '31 days' WHERE id = {ban_id}")


class PlayerBans(BanCase):
    def test_permissions_and_required_reason(self):
        path, token = self.game(self.white)
        endpoint = path + "/ban"
        _, registrar = self.account("registrar")
        for key, status in (("", 401), (self.white, 403), (registrar, 403), (self.moderator, 409)):
            self.call("POST", endpoint, key, status, REPORT)
        self.call("POST", path + "/join", self.black)
        for key in (self.moderator, registrar, self.admin):
            self.call("POST", path + "/messages", key, 403, {"text": "test"}, token)
        for extra in ({"reason": " "}, {"reason": "я" * 301}, {"decision": "permanent"}):
            self.call("POST", endpoint, self.moderator, 400, REPORT | extra)
        # Old records may contain a staff account or no username at all.
        admin_name, _ = self.account("admin")
        for target in (f"'{admin_name}'", f"'{self.judge}'", "NULL"):
            sql(f"UPDATE game_players SET username = {target} "
                f"WHERE game_id = '{path.split('/')[-1]}' AND side = 'white'")
            self.call("POST", endpoint, self.moderator, 409, REPORT)
        self.assertEqual(self.call("GET", path)["status"], "active")

    def test_forfeits_and_automatic_expiry(self):
        previous = self.call("GET", "/leaderboard")
        path, token = self.game(self.white, self.black)
        reverse, _ = self.game(self.black, self.white)
        waiting, _ = self.game(self.white)
        solo, _ = self.game(self.white, self.white)
        invitation, _ = self.game(self.black)
        self.assertEqual(self.call("GET", reverse)["status"], "active")
        ban = self.call("POST", path + "/ban", self.moderator, 201, REPORT)
        self.assertEqual(ban["username"], self.name)
        duration = sql(f"SELECT expires_at - created_at = interval '30 days' FROM user_bans WHERE id = {ban['id']}")
        self.assertEqual(duration, "t")
        for game, winner in ((path, "black"), (reverse, "white"), (waiting, None), (solo, None)):
            state = self.call("GET", game)
            self.assertEqual((state["status"], state["winner"], state["finish_reason"]), ("finished", winner, "ban"))
            notices = [m["text"] for m in state["messages"] if m["type"] == "system"]
            self.assertEqual(len(notices), 1)
            self.assertIn(REPORT["reason"], notices[0])
        expected = previous + [
            dict(username=self.name, games=2, wins=0, losses=2, win_rate=0),
            dict(username=self.opponent, games=2, wins=2, losses=0, win_rate=100),
        ]
        expected.sort(key=lambda row: (-row["wins"], row["losses"], row["username"]))
        self.assertEqual(self.call("GET", "/leaderboard"), expected[:10])
        self.call("POST", "/games", self.white, 403)
        self.call("PATCH", "/users/" + self.name, self.admin, 409, {"role": "registrar"})
        self.call("POST", invitation + "/join", self.white, 403)
        for action, data in (("moves", MOVE), ("messages", {"text": "test"}), ("finish", None)):
            self.call("POST", path + "/" + action, self.white, 403, data, token)
        self.expire(ban["id"])
        self.call("POST", invitation + "/join", self.white)
        self.assertEqual(self.call("GET", path)["winner"], "black")

    def test_ban_during_a_capture_chain(self):
        path, token = self.game(self.white, self.black)
        game = path.split("/")[-1]
        seed_position(game, [(5, 0, "w"), (4, 1, "b"), (2, 3, "b")])
        self.call("POST", path + "/moves", self.white, 200, {"from": [5, 0], "to": [3, 2]}, token)
        self.call("POST", path + "/ban", self.admin, 201, REPORT)
        state = self.call("GET", path)
        self.assertEqual((state["board"][4][1], state["capture_from"], state["captured_cells"]), (".", None, []))
        wait_for(lambda: worker_events(game, "game.finished"))

    def test_concurrent_bans_create_and_move(self):
        path, token = self.game(self.white, self.black)
        _, judge = self.account("moderator")
        with ThreadPoolExecutor(4) as pool:
            bans = [pool.submit(request, "POST", path + "/ban", access=k, body=REPORT) for k in (judge, self.moderator)]
            move = pool.submit(request, "POST", path + "/moves", token, MOVE, access=self.white)
            create = pool.submit(request, "POST", "/games", access=self.white)
        status, _, data = create.result()
        if status == 201:
            self.addCleanup(sql, f"DELETE FROM games WHERE id = '{data['game_id']}'")
            self.addCleanup(redis, "DEL", f"game:{data['game_id']}")
            self.assertEqual(self.call("GET", "/games/" + data["game_id"])["status"], "finished")
        else:
            self.assertEqual(status, 403)
        self.assertIn(move.result()[0], (200, 403, 409))
        self.assertEqual(sorted(job.result()[0] for job in bans), [201, 409])
        self.assertEqual(sql(f"SELECT count(*) FROM user_bans WHERE username = '{self.name}'"), "1")
        state = self.call("GET", path)
        self.assertEqual((state["winner"], len(state["messages"])), ("black", 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
