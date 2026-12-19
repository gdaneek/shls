"""Публичная история ходов и последние шаги в снимке партии."""

import json
import re
import unittest

from support import create_game, redis, request, seed_position, sql


class MoveHistory(unittest.TestCase):
    def setUp(self):
        white = create_game()
        self.game = white["game_id"]
        self.path = "/games/" + self.game
        self.moves = self.path + "/moves"
        self.white = white["player_token"]
        self.addCleanup(redis, "DEL", f"game:{self.game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{self.game}'")
        self.assertEqual(white["game"]["recent_moves"], [])
        status, _, black = request("POST", self.path + "/join")
        self.assertEqual(status, 200)
        self.assertEqual(black["game"]["recent_moves"], [])

    def public(self, path):
        status, _, body = request("GET", path)
        self.assertEqual(status, 200)
        self.assertFalse(re.search(r'[a-f0-9]{64}|"(player_token|access_token|token_hash)"', json.dumps(body), re.I))
        return body

    def move(self, start, target):
        status, _, state = request("POST", self.moves, self.white, {"from": start, "to": target})
        self.assertEqual(status, 200)
        return state["recent_moves"]

    def test_empty_history_and_invalid_requests(self):
        self.assertEqual(self.public(self.moves), {"moves": [], "has_older": False})
        self.assertEqual(self.public(self.path)["recent_moves"], [])
        for game in ("not-a-uuid", "00000000-0000-4000-8000-000000000000"):
            self.assertEqual(request("GET", f"/games/{game}/moves")[0], 404)
        for cursor in ("0", "-1", "12x", "9223372036854775808"):
            self.assertEqual(request("GET", self.moves + "?before=" + cursor)[0], 400)

    def test_move_survives_resignation(self):
        steps = [{"move_no": 1, "side": "white", "from": [5, 0], "to": [4, 1],
                  "capture": None, "promoted": False}]
        self.assertEqual(self.move([5, 0], [4, 1]), steps)
        self.assertEqual(self.public(self.path)["recent_moves"], steps)
        status, _, finished = request("POST", self.path + "/finish", self.white)
        self.assertEqual(status, 200)
        self.assertEqual(finished["recent_moves"], steps)
        self.assertEqual(self.public(self.moves), {"moves": steps, "has_older": False})

    def test_promotion_and_following_capture_are_separate_steps(self):
        seed_position(self.game, [(2, 1, "w"), (1, 2, "b"), (3, 6, "b")])
        first = {"move_no": 1, "side": "white", "from": [2, 1], "to": [0, 3],
                 "capture": [1, 2], "promoted": True}
        second = {"move_no": 2, "side": "white", "from": [0, 3], "to": [4, 7],
                  "capture": [3, 6], "promoted": False}
        self.assertEqual(self.move([2, 1], [0, 3]), [first])
        self.assertEqual(self.public(self.moves), {"moves": [first], "has_older": False})
        self.assertEqual(self.move([0, 3], [4, 7]), [first, second])
        self.assertEqual(self.public(self.moves), {"moves": [first, second], "has_older": False})

    def test_history_pages_and_recent_moves(self):
        sql(f"""INSERT INTO moves (game_id, move_no, player_side, from_cell, to_cell)
                SELECT '{self.game}', n, 'black', 17, 24 FROM generate_series(1, 102) n""")
        steps = [{"move_no": n, "side": "black", "from": [2, 1], "to": [3, 0],
                  "capture": None, "promoted": False} for n in range(1, 103)]
        self.assertEqual(self.public(self.path)["recent_moves"], steps[-12:])
        self.assertEqual(self.public(self.moves), {"moves": steps[2:], "has_older": True})
        self.assertEqual(self.public(self.moves + "?before=3"), {"moves": steps[:2], "has_older": False})
        self.assertEqual(self.public(self.moves + "?before=101"), {"moves": steps[:100], "has_older": False})


if __name__ == "__main__":
    unittest.main(verbosity=2)
