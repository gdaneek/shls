"""Путь партии через PostgreSQL, Redis, RabbitMQ и публичную историю."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import unittest

from support import TOKEN_PATTERN, create_game, outbox_empty, redis, request, sql, wait_for, worker_events


class Flows(unittest.TestCase):
    def setUp(self):
        created = create_game()
        self.game, self.white = created["game_id"], created["player_token"]
        self.path, self.cache = f"/games/{self.game}", f"game:{self.game}"
        self.addCleanup(redis, "DEL", self.cache)
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{self.game}'")
        wait_for(lambda: outbox_empty(self.game))

    def test_database_cache_events_and_concurrent_moves(self):
        self.assertEqual(redis("EXISTS", self.cache, user="maintenance"), "0")
        status, headers, state = request("GET", self.path)
        self.assertEqual((status, headers["x-cache"], state["status"]), (200, "MISS", "waiting"))
        self.assertIn(int(redis("TTL", self.cache, user="maintenance")), range(1, 61))
        self.assertEqual(request("GET", self.path)[1]["x-cache"], "HIT")

        status, _, joined = request("POST", self.path + "/join")
        self.assertEqual((status, joined["side"]), (200, "black"))
        self.assertEqual(redis("EXISTS", self.cache, user="maintenance"), "0")
        self.assertEqual(request("POST", self.path + "/join")[0], 409)
        black = joined["player_token"]
        stored = sql(f"SELECT token_hash FROM game_players WHERE game_id = '{self.game}'")
        expected = [hashlib.sha256(token.encode()).hexdigest() for token in (self.white, black)]
        self.assertCountEqual(stored.lower().splitlines(), expected)

        moves = self.path + "/moves"
        move = {"from": [5, 0], "to": [4, 1]}
        for token, code in ((None, 401), ("invalid", 403), (black, 409)):
            self.assertEqual(request("POST", moves, token, move)[0], code)
        self.assertEqual(request("POST", moves, self.white, {"from": "a1"})[0], 400)
        self.assertEqual(request("POST", moves, self.white, move | {"to": [3, 2]})[0], 422)
        status, _, moved = request("POST", moves, self.white, move)
        self.assertEqual((status, moved["current_turn"], moved["version"]), (200, "black", 3))
        self.assertEqual(sql(f"SELECT from_cell, to_cell FROM moves WHERE game_id = '{self.game}'"), "40|33")

        def move_black(index):
            target = [3, 2 * index]
            return request("POST", moves, black, {"from": [2, 1], "to": target}, pod=f"game-api-{index}")[0]

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(move_black, range(2)), [200, 409])
        status, _, final = request("POST", self.path + "/finish", self.white)
        self.assertEqual((status, final["status"], final["winner"]), (200, "finished", "black"))
        self.assertEqual(request("POST", moves, black, move)[0], 409)
        self.assertEqual(len(final["recent_moves"]), 2)
        public = request("GET", self.path)[2]
        self.assertTrue(TOKEN_PATTERN.search(json.dumps(public)) is None, "credentials in public game")
        self.assertEqual(public, final)
        wait_for(lambda: outbox_empty(self.game))
        # Повторная доставка одного event_id допустима.
        events = wait_for(lambda: worker_events(self.game, "game.finished"))
        self.assertEqual(json.loads(events[0]["payload"])["data"]["winner"], "black")
        types = {e["event_id"]: e["event_type"] for e in worker_events(self.game)}
        self.assertEqual(list(types.values()), ["game.created", "player.joined", "move.made", "move.made", "game.finished"])

    def test_chat_invalidates_snapshot_without_changing_board_version(self):
        chat = self.path + "/messages"
        data = {"text": "Привет!"}
        self.assertEqual(request("POST", chat, body=data)[0], 401)
        self.assertEqual(request("POST", chat, self.white, data | {"type": "system"})[0], 400)
        _, _, before = request("GET", self.path)
        status, _, sent = request("POST", chat, self.white, data)
        self.assertEqual((status, sent["type"], sent["text"]), (201, "player", data["text"]))
        _, headers, after = request("GET", self.path)
        self.assertEqual((headers["x-cache"], after), ("MISS", before | {"messages": [sent]}))
        self.assertEqual(request("POST", self.path + "/finish", self.white)[0], 200)
        self.assertEqual(request("POST", chat, self.white, data)[0], 409)

    def test_reader_replaces_obsolete_cache_but_not_another_readers_lock(self):
        _, _, state = request("GET", self.path)
        redis("SET", self.cache, json.dumps(state | {"rules_version": 1}), "EX", 60)
        self.assertEqual(request("GET", self.path)[2], state)
        self.assertEqual(request("GET", self.path)[1]["x-cache"], "HIT")
        redis("SET", self.cache, "loading:other", "EX", 5)
        self.assertEqual(request("GET", self.path)[2], state)
        self.assertEqual(redis("GET", self.cache), "loading:other")


if __name__ == "__main__":
    unittest.main(verbosity=2)
