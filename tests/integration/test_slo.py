"""Проверяет сто чтений партии, p95 и доставку пяти событий."""

import json
import time
import unittest

from support import API_CURL, api_exec, create_game, is_initial_game, p95, wait_for, worker_events


class ServiceLevels(unittest.TestCase):
    def test_correct_reads_and_latency(self):
        game = create_game()["game_id"]
        times = []
        url = f"https://game-api:8000/games/{game}"
        for pod in ("game-api-0", "game-api-1"):
            # One kubectl exec per pod. curl times each read and separates records with ASCII RS.
            raw = api_exec(*API_CURL, "-sS", "--max-time", "5", "-H", "Connection: close",
                           "-w", "\n%{http_code} %{time_total}\x1e", *([url] * 50), pod=pod, check=False)
            for record in raw.split("\x1e"):
                try:
                    body, metrics = record.rsplit("\n", 1)
                    status, elapsed = metrics.split()
                    if status == "200" and is_initial_game(json.loads(body), game):
                        times.append(float(elapsed))
                except ValueError:
                    continue
        self.assertGreaterEqual(len(times), 99, f"correct reads: {len(times)}/100")
        latency = p95(times)
        self.assertLessEqual(latency, 0.5)
        print(f"Correct reads: {len(times)}/100; p95={latency:.6f}s")

    def test_five_events_within_fifteen_seconds(self):
        for sample in range(5):
            with self.subTest(sample=sample):
                deadline = time.monotonic() + 15
                game = create_game()["game_id"]
                wait_for(lambda: worker_events(game, "game.created"), seconds=deadline - time.monotonic())
                self.assertLessEqual(time.monotonic(), deadline)


if __name__ == "__main__":
    unittest.main(verbosity=2)
