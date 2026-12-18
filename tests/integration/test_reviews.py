"""Проверка решений администратора и истории блокировок."""

from datetime import datetime, timedelta, timezone
import json
import unittest

from test_bans import BanCase, REPORT


def tomorrow():
    return (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


class BanReviews(BanCase):
    def history(self):
        return self.call("GET", f"/bans?username={self.name}", self.admin)

    def test_private_history_filters(self):
        game, _ = self.game(self.white, self.black)
        ban = self.call("POST", game + "/ban", self.moderator, 201, REPORT)
        _, registrar = self.account("registrar")
        for key, code in (("", 401), (registrar, 403), (self.moderator, 403), (self.black, 403)):
            self.call("GET", "/bans", key, code)
        row, = self.history()
        self.assertEqual(row, ban)
        self.assertEqual((row["status"], row["issued_by"]), ("pending", self.judge))
        for query in ("status=invalid", "username=*", "username="):
            self.call("GET", "/bans?" + query, self.admin, 400)
        for user, state in ((self.opponent, "pending"), (self.name, "expired")):
            self.assertEqual(self.call("GET", f"/bans?username={user}&status={state}", self.admin), [])

    def test_review_and_early_lift(self):
        game, _ = self.game(self.white, self.black)
        ban = self.call("POST", game + "/ban", self.moderator, 201, REPORT)
        endpoint = f"/bans/{ban['id']}"
        pending = "/bans?status=pending"
        decision = {"decision": "temporary", "expires_at": tomorrow(), "comment": "Закрытая заметка"}
        for key, code in (("", 401), (self.moderator, 403), (self.black, 403)):
            self.call("GET", pending, key, code)
            self.call("PATCH", endpoint, key, code, decision)
        self.assertIn(ban["id"], [row["id"] for row in self.call("GET", pending, self.admin)])
        self.call("PATCH", endpoint, self.admin, 200, decision)
        self.call("PATCH", endpoint, self.admin, 409, decision)
        self.assertNotIn(ban["id"], [row["id"] for row in self.call("GET", pending, self.admin)])
        row, = self.history()
        self.assertEqual((row["issued_by"], row["status"], row["comment"]),
                         (self.judge, "temporary", decision["comment"]))
        self.assertTrue(row["reviewed_by"])
        self.assertNotIn(decision["comment"], json.dumps(self.call("GET", game), ensure_ascii=False))
        self.call("POST", "/games", self.white, 403)
        self.call("PATCH", endpoint, self.admin, 200, {"decision": "lift"})
        self.call("PATCH", endpoint, self.admin, 409, {"decision": "lift"})
        lifted, = self.history()
        self.assertEqual(lifted["status"], "lifted")
        self.assertEqual(lifted["lifted_by"], row["reviewed_by"])
        self.game(self.white)
        self.assertEqual(self.call("GET", game)["winner"], "black")

    def test_expired_case_cannot_be_reopened(self):
        game, _ = self.game(self.white, self.black)
        ban = self.call("POST", game + "/ban", self.moderator, 201, REPORT)
        self.expire(ban["id"])
        self.call("PATCH", f"/bans/{ban['id']}", self.admin, 409, {"decision": "permanent"})
        self.assertEqual(self.history()[0]["status"], "expired")
        self.game(self.white)

    def test_direct_temporary_and_permanent_bans(self):
        body = {"username": self.name, "reason": "Нарушение", "decision": "temporary"}
        self.call("POST", "/bans", self.moderator, 403, body | {"expires_at": tomorrow()})
        self.call("POST", "/bans", self.admin, 400, body)
        self.call("POST", "/bans", self.admin, 400, body | {"expires_at": "2000-01-01T00:00:00Z"})
        ban = self.call("POST", "/bans", self.admin, 201, body | {"expires_at": tomorrow()})
        self.call("POST", "/games", self.white, 403)
        self.expire(ban["id"])
        game, _ = self.game(self.white, self.black)
        ban = self.call("POST", "/bans", self.admin, 201, body | {"decision": "permanent"})
        self.assertEqual(self.call("GET", game)["winner"], "black")
        self.assertCountEqual([row["status"] for row in self.history()], ["expired", "permanent"])
        self.call("POST", "/games", self.white, 403)
        self.call("PATCH", f"/bans/{ban['id']}", self.admin, 200, {"decision": "lift"})
        self.game(self.white)


if __name__ == "__main__":
    unittest.main(verbosity=2)
