"""Проверка решений администратора и истории блокировок."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import unittest

from support import request, sql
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
        self.call("PATCH", endpoint, self.admin, 200, {"decision": "lift", "comment": "Снято досрочно"})
        self.call("PATCH", endpoint, self.admin, 409, {"decision": "lift"})
        lifted, = self.history()
        self.assertEqual(lifted["status"], "lifted")
        self.assertEqual(lifted["lifted_by"], row["reviewed_by"])
        self.assertEqual(lifted["comment"], decision["comment"])
        self.assertEqual(lifted["lift_comment"], "Снято досрочно")
        self.assertIsNotNone(lifted["reviewed_at"])
        self.assertIsNotNone(lifted["lifted_at"])
        self.game(self.white)
        self.assertEqual(self.call("GET", game)["winner"], "black")

    def test_expired_case_cannot_be_reopened(self):
        game, _ = self.game(self.white, self.black)
        ban = self.call("POST", game + "/ban", self.moderator, 201, REPORT)
        # Set the clock boundary in this case only, without waiting 30 days.
        sql("UPDATE user_bans SET created_at = now() - interval '720 hours', "
            f"expires_at = now() WHERE id = {ban['id']}")
        self.call("PATCH", f"/bans/{ban['id']}", self.admin, 409, {"decision": "permanent"})
        self.assertEqual(self.history()[0]["status"], "expired")
        self.game(self.white)

    def test_reject_bad_decisions_and_staff_targets(self):
        body = {"reason": "Нарушение", "decision": "permanent"}
        admin, _ = self.account("admin")
        registrar, key = self.account("registrar")
        for target in (admin, registrar, self.judge):
            self.call("POST", "/bans", self.admin, 409, body | {"username": target})
        self.call("POST", "/bans", key, 403, body | {"username": self.name})
        self.call("POST", "/bans", self.admin, 400, body | {"username": self.name, "expires_at": tomorrow()})
        game, _ = self.game(self.white, self.black)
        ban = self.call("POST", game + "/ban", self.moderator, 201, REPORT)
        path = f"/bans/{ban['id']}"
        self.call("PATCH", path, key, 403, {"decision": "lift"})
        for data in ({"decision": "other"}, {"decision": "lift", "extra": 1},
                     {"decision": "permanent", "comment": "   "}, {"decision": "temporary"},
                     {"decision": "temporary", "expires_at": "2099-02-31T10:00:00Z"},
                     {"decision": "temporary", "expires_at": "2000-01-01T00:00:00Z"}):
            self.call("PATCH", path, self.admin, 400, data)
        for invalid in ("0", "12x", "9223372036854775808", "9223372036854775807"):
            self.call("PATCH", "/bans/" + invalid, self.admin, 404, {"decision": "lift"})
        self.call("PATCH", path, self.admin, 200, {"decision": "lift"})
        self.game(self.white)

    def test_only_one_administrator_can_confirm_a_ban(self):
        game, _ = self.game(self.white, self.black)
        ban = self.call("POST", game + "/ban", self.moderator, 201, REPORT)
        path = f"/bans/{ban['id']}"
        _, other_admin = self.account("admin")
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(request, "PATCH", path, access=key, body={"decision": "permanent"})
                    for key in (self.admin, other_admin)]
        self.assertEqual(sorted(job.result()[0] for job in jobs), [200, 409])
        row, = self.history()
        self.assertEqual(row["status"], "permanent")
        self.assertIsNone(row["expires_at"])
        self.assertEqual(len(self.call("GET", game)["messages"]), 1)

    def test_direct_temporary_and_permanent_bans(self):
        body = {"username": self.name, "reason": "Нарушение", "decision": "temporary"}
        self.call("POST", "/bans", self.moderator, 403, body | {"expires_at": tomorrow()})
        self.call("POST", "/bans", self.admin, 400, body)
        self.call("POST", "/bans", self.admin, 400, body | {"expires_at": "2000-01-01T00:00:00Z"})
        ban = self.call("POST", "/bans", self.admin, 201, body | {"expires_at": tomorrow()})
        self.assertEqual(ban["status"], "temporary")
        self.assertIsNone(ban["game_id"])
        self.call("POST", "/bans", self.admin, 409, body | {"decision": "permanent"})
        self.call("POST", "/games", self.white, 403)
        self.expire(ban["id"])
        game, _ = self.game(self.white, self.black)
        ban = self.call("POST", "/bans", self.admin, 201, body | {"decision": "permanent"})
        state = self.call("GET", game)
        self.assertEqual(state["winner"], "black")
        self.assertIn("бессрочно", state["messages"][-1]["text"])
        self.assertCountEqual([row["status"] for row in self.history()], ["expired", "permanent"])
        self.call("POST", "/games", self.white, 403)
        self.call("PATCH", f"/bans/{ban['id']}", self.admin, 200, {"decision": "lift"})
        self.game(self.white)


if __name__ == "__main__":
    unittest.main(verbosity=2)
