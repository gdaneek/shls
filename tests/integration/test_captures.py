"""Проверяем сохранение цепочки в БД, истории ходов и событиях."""

import json
import unittest

from support import (DISRUPTIVE, joined_game, kubectl, outbox_empty,
                     redis, request, sql, wait_for, worker_events)


class Captures(unittest.TestCase):
    def setUp(self):
        self.game, self.white, _ = joined_game()
        self.path = f"/games/{self.game}"
        self.addCleanup(redis, "DEL", f"game:{self.game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{self.game}'")
        board = "........" "..b....." ".w......" "......b." + "." * 32
        sql(f"UPDATE games SET board = '{board}', version = version + 1 WHERE id = '{self.game}'")
        redis("DEL", f"game:{self.game}")

    def move(self, start, target):
        status, _, state = request("POST", self.path + "/moves", self.white, {"from": start, "to": target})
        self.assertEqual(status, 200)
        return state

    def test_promotion_history_and_win_event(self):
        first = self.move([2, 1], [0, 3])
        wait_for(lambda: outbox_empty(self.game))
        _, headers, saved = request("GET", self.path)
        self.assertEqual((headers["x-cache"], saved), ("MISS", first))
        final = self.move([0, 3], [4, 7])
        self.assertEqual((final["status"], final["winner"]), ("finished", "white"))
        steps = request("GET", self.path + "/moves")[2]["moves"]
        self.assertEqual(steps, final["recent_moves"])
        self.assertEqual([(m["move_no"], m["capture"], m["promoted"]) for m in steps],
                         [(1, [1, 2], True), (2, [3, 6], False)])
        events = wait_for(lambda: worker_events(self.game, "game.finished"))
        self.assertEqual(json.loads(events[0]["payload"])["data"]["winner"], "white")
        # A retried publication keeps its event ID. Check first deliveries in order.
        types = {e["event_id"]: e["event_type"] for e in worker_events(self.game)}
        self.assertEqual(list(types.values()),
                         ["game.created", "player.joined", "move.made", "move.made", "game.finished"])

    @DISRUPTIVE
    def test_chain_survives_api_restart(self):
        first = self.move([2, 1], [0, 3])
        kubectl("rollout", "restart", "statefulset/game-api")
        kubectl("rollout", "status", "statefulset/game-api", "--timeout=60s", timeout=65)
        redis("DEL", f"game:{self.game}")
        self.assertEqual(request("GET", self.path)[2], first)
        self.assertEqual(self.move([0, 3], [4, 7])["winner"], "white")


if __name__ == "__main__":
    unittest.main(verbosity=2)
