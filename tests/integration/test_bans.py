"""Права модератора, технические поражения и решение администратора."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import unittest

from support import request, sql
from test_access import AccountCase

REPORT = {"side": "white", "reason": "Оскорбление соперника"}


class PlayerBans(AccountCase):
    def setUp(self):
        self.judge, self.moderator = self.account("moderator")
        self.opponent, self.black = self.account("player")
        self.name, self.white = self.account("player")
        self.addCleanup(sql, f"DELETE FROM user_bans WHERE username = '{self.name}'")
        self.path, self.token = self.game(self.white, self.black)

    def test_forfeits_leaderboard_and_automatic_expiry(self):
        previous = self.call("GET", "/leaderboard", "")
        reverse, _ = self.game(self.black, self.white)
        waiting, _ = self.game(self.white)
        solo, _ = self.game(self.white, self.white)
        ban = self.call("POST", self.path + "/ban", self.moderator, 201, REPORT)
        self.assertEqual((ban["username"], ban["status"], ban["issued_by"]), (self.name, "pending", self.judge))
        row = f"WHERE id = {ban['id']}"
        self.assertEqual(sql(f"SELECT expires_at - created_at = interval '30 days' FROM user_bans {row}"), "t")
        for game, winner in ((self.path, "black"), (reverse, "white"), (waiting, None), (solo, None)):
            state = self.call("GET", game, "")
            self.assertEqual((state["status"], state["winner"], state["finish_reason"]), ("finished", winner, "ban"))
            notice, = state["messages"]
            self.assertEqual(notice["type"], "system")
            self.assertIn(REPORT["reason"], notice["text"])
        expected = previous + [
            dict(username=self.name, games=2, wins=0, losses=2, win_rate=0),
            dict(username=self.opponent, games=2, wins=2, losses=0, win_rate=100),
        ]
        expected.sort(key=lambda entry: (-entry["wins"], entry["losses"], entry["username"]))
        self.assertEqual(self.call("GET", "/leaderboard", ""), expected[:10])
        self.call("POST", "/games", self.white, 403)
        self.call("POST", self.path + "/finish", self.white, 403, token=self.token)
        self.call("PATCH", "/users/" + self.name, self.admin, 409, {"role": "registrar"})
        sql(f"UPDATE user_bans SET created_at = now() - interval '30 days', expires_at = now() {row}")
        self.call("PATCH", f"/bans/{ban['id']}", self.admin, 409, {"decision": "permanent"})
        self.game(self.white)

    def test_private_review_and_early_lift(self):
        endpoint = self.path + "/ban"
        _, registrar = self.account("registrar")
        for key in (registrar, self.black):
            self.call("POST", endpoint, key, 403, REPORT)
        for extra in ({"reason": " "}, {"decision": "permanent"}):
            self.call("POST", endpoint, self.moderator, 400, REPORT | extra)
        ban = self.call("POST", endpoint, self.moderator, 201, REPORT)
        review = f"/bans/{ban['id']}"
        for key in (self.black, self.moderator, registrar):
            self.call("GET", "/bans", key, 403)
            self.call("PATCH", review, key, 403, {"decision": "lift"})
        tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
        decision = {"decision": "temporary", "expires_at": tomorrow.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "comment": "Закрытая заметка"}
        self.call("PATCH", review, self.admin, 400, decision | {"expires_at": "2099-02-31T10:00:00Z"})
        self.call("PATCH", review, self.admin, 200, decision)
        row, = self.call("GET", f"/bans?username={self.name}&status=temporary", self.admin)
        self.assertEqual(row["comment"], decision["comment"])
        self.assertNotIn(decision["comment"], json.dumps(self.call("GET", self.path, ""), ensure_ascii=False))
        self.call("PATCH", review, self.admin, 200, {"decision": "lift"})
        self.game(self.white)
        self.assertEqual(self.call("GET", self.path, "")["winner"], "black")

    def test_only_one_permanent_ban_can_be_issued(self):
        body = {"username": self.name, "reason": "Нарушение", "decision": "permanent"}
        self.call("POST", "/bans", self.moderator, 403, body)
        self.call("POST", "/bans", self.admin, 409, body | {"username": self.judge})
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(request, "POST", "/bans", access=self.admin, body=body) for _ in range(2)]
        self.assertCountEqual([job.result()[0] for job in jobs], [201, 409])
        row, = self.call("GET", f"/bans?username={self.name}", self.admin)
        self.assertEqual(row["status"], "permanent")
        self.assertIsNone(row["expires_at"])
        self.call("POST", "/games", self.white, 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
