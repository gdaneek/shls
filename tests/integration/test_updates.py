"""Зритель получает доску и чат через одно HTTPS-соединение до конца партии."""

import http.client
import json
import os
import re
import time
import unittest
from urllib.parse import urlsplit

from support import client_tls, create_game, redis, request, sql


@unittest.skipUnless(os.environ.get("CHECKERS_HOST_TEST") == "1" or os.environ.get("FRONTEND_URL"),
                     "set CHECKERS_HOST_TEST=1 or FRONTEND_URL to check the published host port")
class Updates(unittest.TestCase):
    def open_stream(self, game):
        url = urlsplit(os.environ.get("FRONTEND_URL", "https://127.0.0.1:8000"))
        self.assertEqual(url.scheme, "https")
        conn = http.client.HTTPSConnection(url.hostname, url.port, context=client_tls(), timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", f"/api/games/{game}/updates")
        response = conn.getresponse()
        self.addCleanup(response.close)
        return response

    def assert_snapshot(self, stream, expected):
        line = stream.readline(128 * 1024)
        self.assertTrue(line.endswith(b"\n"))
        self.assertFalse(re.search(rb'[a-f0-9]{64}|"(player_token|access_token|token_hash)"', line, re.I))
        self.assertEqual(json.loads(line), expected)

    def assert_finished(self, stream, expected):
        self.assert_snapshot(stream, expected)
        start = time.monotonic()
        self.assertEqual(stream.read(1), b"")
        self.assertLess(time.monotonic() - start, 2)

    def test_invalid_id(self):
        self.assertEqual(self.open_stream("not-a-uuid").status, 404)

    def test_public_game_updates(self):
        white = create_game()
        game = white["game_id"]
        path = "/games/" + game
        self.addCleanup(redis, "DEL", f"game:{game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{game}'")

        start = time.monotonic()
        stream = self.open_stream(game)
        self.assertEqual(stream.status, 200)
        self.assertEqual(stream.headers.get_content_type(), "application/x-ndjson")
        self.assertIn("no-store", stream.getheader("Cache-Control", ""))
        self.assertEqual(white["game"]["status"], "waiting")
        self.assert_snapshot(stream, white["game"])
        first = time.monotonic()
        self.assertLess(first - start, 4)
        self.assert_snapshot(stream, white["game"])
        self.assertAlmostEqual(time.monotonic() - first, 5, delta=1.5)

        status, _, black = request("POST", path + "/join")
        self.assertEqual(status, 200)
        self.assert_snapshot(stream, black["game"])

        move = {"from": [5, 0], "to": [4, 1]}
        status, _, moved = request("POST", path + "/moves", white["player_token"], move)
        self.assertEqual(status, 200)
        self.assert_snapshot(stream, moved)

        text = {"text": "Привет!\nМой ход."}
        status, _, message = request("POST", path + "/messages", black["player_token"], text)
        self.assertEqual(status, 201)
        self.assert_snapshot(stream, moved | {"messages": [message]})

        status, _, finished = request("POST", path + "/finish", black["player_token"])
        self.assertEqual(status, 200)
        self.assertEqual(finished["status"], "finished")
        self.assert_finished(stream, finished)

        reopened = self.open_stream(game)
        self.assertEqual(reopened.status, 200)
        self.assert_finished(reopened, finished)


if __name__ == "__main__":
    unittest.main(verbosity=2)
