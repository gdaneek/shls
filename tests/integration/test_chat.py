"""Игра и публичный чат используют один UUID, но версии доски зависят только от ходов."""

import hashlib
import secrets
import unittest

from support import create_game, redis, request, sql


class Chat(unittest.TestCase):
    def setUp(self):
        self.other = "guest_" + secrets.token_hex(8)
        self.key = secrets.token_hex(32)
        digest = hashlib.sha256(self.key.encode()).hexdigest()
        sql(f"INSERT INTO app_users (username, role, token_hash) VALUES ('{self.other}', 'player', '{digest}')")
        self.addCleanup(sql, f"DELETE FROM app_users WHERE username = '{self.other}'")
        white = create_game()
        self.game = white["game_id"]
        self.path = "/games/" + self.game
        self.chat = self.path + "/messages"
        self.white = white["player_token"]
        self.addCleanup(redis, "DEL", f"game:{self.game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{self.game}'")

    def test_only_named_participants_can_post_before_finish(self):
        data = {"text": "Привет!"}
        self.assertEqual(request("POST", self.chat, self.white, data, access="")[0], 401)
        self.assertEqual(request("POST", self.chat, body=data)[0], 401)
        self.assertEqual(request("POST", self.chat, "invalid", data)[0], 403)
        self.assertEqual(request("POST", self.chat, self.white, data, access=self.key)[0], 403)
        for body in ({}, {"text": 1}, {"text": "   "}, {"text": "x" * 301},
                     data | {"type": "system"}, data | {"username": "impersonated"}):
            self.assertEqual(request("POST", self.chat, self.white, body)[0], 400)
        status, _, joined = request("POST", self.path + "/join", access=self.key)
        self.assertEqual(status, 200)
        black = joined["player_token"]
        status, _, message = request("POST", self.chat, black, data, access=self.key)
        self.assertEqual(status, 201)
        self.assertEqual(set(message), {"id", "username", "type", "text", "created_at"})
        self.assertEqual((message["username"], message["type"], message["text"]),
                         (self.other, "player", data["text"]))
        sql(f"UPDATE game_players SET username = NULL WHERE game_id = '{self.game}' AND side = 'white'")
        self.assertEqual(request("POST", self.chat, self.white, data)[0], 403)
        self.assertEqual(request("POST", self.path + "/finish", black, access=self.key)[0], 200)
        self.assertEqual(request("POST", self.chat, black, data, access=self.key)[0], 409)
        self.assertEqual(sql(f"SELECT count(*) FROM game_messages WHERE game_id = '{self.game}'"), "1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
