"""Публичный HTTPS-поток присылает снимки до завершения игры."""

import http.client
import json
import os
import time
import unittest
from urllib.parse import urlsplit

from support import TOKEN_PATTERN, client_tls, create_game, redis, request, sql


@unittest.skipUnless(os.environ.get("CHECKERS_HOST_TEST") == "1" or os.environ.get("FRONTEND_URL"),
                     "set CHECKERS_HOST_TEST=1 or FRONTEND_URL to check the published host port")
class Updates(unittest.TestCase):
    def test_public_game_updates(self):
        white = create_game()
        game = white["game_id"]
        self.addCleanup(redis, "DEL", f"game:{game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{game}'")
        url = urlsplit(os.environ.get("FRONTEND_URL", "https://127.0.0.1:8000"))
        self.assertEqual(url.scheme, "https")
        conn = http.client.HTTPSConnection(url.hostname, url.port, context=client_tls(), timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", f"/api/games/{game}/updates")
        with conn.getresponse() as stream:
            self.assertEqual(stream.status, 200)
            self.assertEqual(stream.headers.get_content_type(), "application/x-ndjson")
            self.assertIn("no-store", stream.getheader("Cache-Control", ""))
            line = stream.readline(128 * 1024).decode()
            self.assertTrue(TOKEN_PATTERN.search(line) is None, "credentials in public stream")
            self.assertEqual(json.loads(line), white["game"])
            start = time.monotonic()
            self.assertEqual(json.loads(stream.readline()), white["game"])
            self.assertAlmostEqual(time.monotonic() - start, 3, delta=1)
            status, _, final = request("POST", f"/games/{game}/finish", white["player_token"])
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(stream.readline()), final)
            self.assertEqual(stream.read(1), b"")


if __name__ == "__main__":
    unittest.main(verbosity=2)
