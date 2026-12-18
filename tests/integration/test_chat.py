"""Игра и публичный чат используют один UUID, но версии доски зависят только от ходов."""

import hashlib
import secrets
import unittest

from support import create_game, outbox_empty, redis, request, sql, wait_for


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

    def test_board_cache_does_not_hide_new_messages(self):
        wait_for(lambda: outbox_empty(self.game))
        _, _, board = request("GET", self.path)
        self.assertEqual(board["messages"], [])
        self.assertFalse(board["has_older"])
        text = "😀" * 300
        status, _, message = request("POST", self.chat, self.white, {"text": text})
        self.assertEqual(status, 201)
        self.assertEqual(message["text"], text)
        status, headers, updated = request("GET", self.path)
        self.assertEqual((status, headers["x-cache"]), (200, "MISS"))
        self.assertEqual(updated, board | {"messages": [message]})
        _, headers, cached = request("GET", self.path)
        self.assertEqual((headers["x-cache"], cached), ("HIT", updated))
        _, _, joined = request("POST", self.path + "/join", access=self.key)
        self.assertEqual(joined["game"]["messages"], [message])
        _, _, moved = request("POST", self.path + "/moves", self.white, {"from": [5, 0], "to": [4, 1]})
        self.assertEqual(moved["messages"], [message])
        _, _, finished = request("POST", self.path + "/finish", self.white)
        self.assertEqual(finished["messages"], [message])
        self.assertEqual(request("GET", self.chat)[2], {"messages": [message], "has_older": False})

    def test_competing_reader_cannot_replace_an_inflight_fill(self):
        wait_for(lambda: outbox_empty(self.game))
        key = f"game:{self.game}"
        marker = "loading:" + secrets.token_hex(16)
        redis("SET", key, marker, "EX", "5")
        status, headers, board = request("GET", self.path)
        self.assertEqual((status, headers["x-cache"], board["messages"]), (200, "MISS", []))
        self.assertEqual(redis("GET", key), marker)
        status, _, sent = request("POST", self.chat, self.white, {"text": "Ход за белыми"})
        self.assertEqual(status, 201)
        self.assertEqual(redis("EXISTS", key), "0")
        self.assertEqual(request("GET", self.path)[2]["messages"], [sent])
        self.assertEqual(request("GET", self.path)[1]["x-cache"], "HIT")

    def test_public_history_is_ordered_and_paged(self):
        sql(f"""INSERT INTO game_messages (game_id, type, text)
                SELECT '{self.game}', 'system', n::text FROM generate_series(1, 32) n""")
        status, _, page = request("GET", self.path)
        self.assertEqual(status, 200)
        self.assertTrue(page["has_older"])
        self.assertEqual([m["text"] for m in page["messages"]], [str(n) for n in range(3, 33)])
        first = page["messages"][0]
        self.assertIsNone(first["username"])
        self.assertEqual(first["type"], "system")
        status, _, older = request("GET", self.chat + f"?before={first['id']}")
        self.assertEqual(status, 200)
        self.assertEqual([m["text"] for m in older["messages"]], ["1", "2"])
        self.assertFalse(older["has_older"])
        for cursor in ("-1", "0", "12x", "9223372036854775808"):
            self.assertEqual(request("GET", self.chat + "?before=" + cursor)[0], 400)
        self.assertEqual(request("GET", "/games/00000000-0000-4000-8000-000000000000/messages")[0], 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
