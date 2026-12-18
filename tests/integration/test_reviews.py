"""Проверка решений администратора и истории блокировок."""

import unittest

from test_bans import BanCase, REPORT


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
