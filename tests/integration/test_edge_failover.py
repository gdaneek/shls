"""При остановке активного HAProxy партия продолжается по тому же HTTPS-адресу."""

import time
import unittest
from urllib.parse import urlsplit

from support import DISRUPTIVE, compose, joined_game, public_url, redis, request, sql, stopped, wait_for


def owns_address(service):
    addresses = compose("exec", "-T", service, "ip", "-o", "-4", "addr", "show", "dev", "eth0")
    return f"{urlsplit(public_url()).hostname}/32" in addresses.split()


@DISRUPTIVE
class EdgeFailover(unittest.TestCase):
    def test_continue_game_on_backup(self):
        wait_for(lambda: owns_address("keepalived") and not owns_address("keepalived-backup"))
        game, white, _ = joined_game()
        self.addCleanup(redis, "DEL", f"game:{game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{game}'")
        path = f"/games/{game}"
        self.assertEqual(request("GET", path, via_frontend=True)[2]["version"], 2)
        start = time.monotonic()
        with stopped("haproxy"):
            wait_for(lambda: owns_address("keepalived-backup") and not owns_address("keepalived"))
            move = {"from": [5, 0], "to": [4, 1]}
            status, _, state = request("POST", path + "/moves", white, move, via_frontend=True)
            self.assertEqual((status, state["version"]), (200, 3))
            print(f"Move accepted on backup in {time.monotonic() - start:.2f}s")
        wait_for(lambda: owns_address("keepalived") and not owns_address("keepalived-backup"))
        self.assertEqual(request("GET", path, via_frontend=True)[2]["version"], 3)
        self.assertEqual(sql(f"SELECT count(*) FROM moves WHERE game_id = '{game}'"), "1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
