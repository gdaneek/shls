"""Проверяет привязку сторон к аккаунтам и публичную таблицу лидеров."""

import hashlib
import json
import secrets
import unittest

from support import redis, request, seed_position, sql


class Leaderboard(unittest.TestCase):
    def setUp(self):
        self.alice, self.alice_key = self.player()
        self.bob, self.bob_key = self.player()

    def player(self):
        name = "lb_" + secrets.token_hex(8)
        key = secrets.token_hex(32)
        digest = hashlib.sha256(key.encode()).hexdigest()
        sql(f"INSERT INTO app_users (username, role, token_hash) VALUES ('{name}', 'player', '{digest}')")
        self.addCleanup(sql, f"DELETE FROM app_users WHERE username = '{name}'")
        return name, key

    def create(self):
        status, _, white = request("POST", "/games", access=self.alice_key)
        self.assertEqual(status, 201)
        game = white["game_id"]
        self.addCleanup(redis, "DEL", f"game:{game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{game}'")
        return game, white["player_token"]

    def join(self, game, key):
        status, _, black = request("POST", f"/games/{game}/join", access=key)
        self.assertEqual(status, 200)
        return black["player_token"]

    def standings(self):
        status, _, rows = request("GET", "/leaderboard")
        self.assertEqual(status, 200)
        self.assertIsInstance(rows, list)
        self.assertLessEqual(len(rows), 10)
        for row in rows:
            self.assertEqual(set(row), {"username", "games", "wins", "losses", "win_rate"})
        return rows

    def test_side_requires_its_account_and_player_token(self):
        game, white = self.create()
        path = f"/games/{game}"
        self.assertEqual(request("GET", path)[2]["players"], {"white": self.alice, "black": None})
        black = self.join(game, self.bob_key)
        players = {"white": self.alice, "black": self.bob}
        status, _, state = request("GET", path)
        self.assertEqual(status, 200)
        public = json.dumps(state)
        for secret in (self.alice_key, self.bob_key, white, black):
            self.assertFalse(secret in public or hashlib.sha256(secret.encode()).hexdigest() in public.lower())
        self.assertEqual(state["players"], players)
        move = {"from": [5, 0], "to": [4, 1]}
        self.assertEqual(request("POST", path + "/moves", white, move, access=self.bob_key)[0], 403)
        self.assertEqual(request("POST", path + "/finish", black, access=self.alice_key)[0], 403)
        status, _, moved = request("POST", path + "/moves", white, move, access=self.alice_key)
        self.assertEqual((status, moved["players"]), (200, players))
        status, _, finished = request("POST", path + "/finish", black, access=self.bob_key)
        self.assertEqual((status, finished["players"], finished["winner"]), (200, players, "white"))

    def test_wins_by_capture_and_resignation(self):
        previous = self.standings()
        game, white = self.create()
        self.join(game, self.bob_key)
        self.assertEqual(self.standings(), previous)
        seed_position(game, [(5, 0, "w"), (4, 1, "b")])
        status, _, state = request("POST", f"/games/{game}/moves", white,
                                   {"from": [5, 0], "to": [3, 2]}, access=self.alice_key)
        self.assertEqual((status, state["winner"]), (200, "white"))

        for loser in ("white", "black"):
            game, white = self.create()
            black = self.join(game, self.bob_key)
            token, key = (white, self.alice_key) if loser == "white" else (black, self.bob_key)
            self.assertEqual(request("POST", f"/games/{game}/finish", token, access=key)[0], 200)

        expected = previous + [
            dict(username=self.alice, games=3, wins=2, losses=1, win_rate=66.7),
            dict(username=self.bob, games=3, wins=1, losses=2, win_rate=33.3),
        ]
        expected.sort(key=lambda row: (-row["wins"], row["losses"], row["username"]))
        self.assertEqual(self.standings(), expected[:10])

    def test_unplayed_self_play_and_legacy_games_do_not_count(self):
        previous = self.standings()
        game, white = self.create()
        self.assertEqual(request("POST", f"/games/{game}/finish", white, access=self.alice_key)[0], 200)
        game, white = self.create()
        self.join(game, self.alice_key)
        self.assertEqual(request("POST", f"/games/{game}/finish", white, access=self.alice_key)[0], 200)

        game, white = self.create()
        self.join(game, self.bob_key)
        sql(f"UPDATE game_players SET username = NULL WHERE game_id = '{game}' AND side = 'white'")
        status, _, state = request("POST", f"/games/{game}/finish", white, access=self.alice_key)
        self.assertEqual((status, state["players"]), (200, {"white": None, "black": self.bob}))
        self.assertEqual(self.standings(), previous)


if __name__ == "__main__":
    unittest.main(verbosity=2)
