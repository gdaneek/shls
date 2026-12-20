"""Проверяет продолжение партии при отказе HAProxy или одного узла K3s."""

import time
import unittest
from urllib.parse import urlsplit

from support import (DISRUPTIVE, api_pods, compose, healthy, joined_game, public_url, ready_api_uids,
                     redis, request, sql, stopped, wait_for, worker_events)


def owns_address(service):
    addresses = compose("exec", "-T", service, "ip", "-o", "-4", "addr", "show", "dev", "eth0")
    return f"{urlsplit(public_url()).hostname}/32" in addresses.split()


@DISRUPTIVE
class EdgeFailover(unittest.TestCase):
    def test_continue_game_without_control_plane(self):
        game, white, _ = joined_game()
        self.addCleanup(redis, "DEL", f"game:{game}")
        self.addCleanup(sql, f"DELETE FROM games WHERE id = '{game}'")
        path = f"/games/{game}"
        pods = ready_api_uids()
        with stopped("k3s"):
            move = {"from": [5, 0], "to": [4, 1]}
            status, _, state = request("POST", path + "/moves", white, move, via_frontend=True)
            self.assertEqual((status, state["version"]), (200, 3))
            self.assertEqual(request("GET", path, via_frontend=True)[2]["version"], 3)
        wait_for(lambda: healthy("k3s") and ready_api_uids() == pods, seconds=90, interval=2)
        self.assertEqual(sql(f"SELECT count(*) FROM moves WHERE game_id = '{game}'"), "1")
        wait_for(lambda: worker_events(game, "move.made"), seconds=30)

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

    def test_continue_game_without_one_worker_node(self):
        for node in ("a", "b"):
            with self.subTest(worker=node):
                game, white, _ = joined_game()
                self.addCleanup(redis, "DEL", f"game:{game}")
                self.addCleanup(sql, f"DELETE FROM games WHERE id = '{game}'")
                path = f"/games/{game}"
                survivor = next(p["metadata"]["name"] for p in api_pods()
                                if p["spec"]["nodeName"] != f"checkers-{node}")

                def reachable():
                    status, headers, body = request("GET", path, via_frontend=True)
                    return status == 200 and headers["x-api-pod"] == survivor and body["version"] == 2

                start = time.monotonic()
                with stopped("k3s-" + node):
                    wait_for(reachable, seconds=45, interval=3)
                    status, headers, body = request("POST", path + "/moves", white,
                                                    {"from": [5, 0], "to": [4, 1]}, via_frontend=True)
                    self.assertEqual((status, headers["x-api-pod"], body["version"]), (200, survivor, 3))
                    elapsed = time.monotonic() - start
                    self.assertLessEqual(elapsed, 60)
                    print(f"checkers-{node} stopped, move on {survivor} in {elapsed:.2f}s")
                # The control plane can still report Ready while kubelet is restarting.
                def recovered():
                    pods = ready_api_uids()
                    return (len(pods) == 2 and healthy("k3s-" + node)
                            and all(request("GET", path, pod=pod)[2]["version"] == 3 for pod in pods)
                            and healthy("event-worker") and healthy("frontend"))

                wait_for(recovered, seconds=90, interval=2)
                self.assertEqual(sql(f"SELECT count(*) FROM moves WHERE game_id = '{game}'"), "1")
                wait_for(lambda: worker_events(game, "move.made"), seconds=30)


if __name__ == "__main__":
    unittest.main(verbosity=2)
