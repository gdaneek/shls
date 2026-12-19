"""Проверяет сто чтений партии, p95 и доставку пяти событий."""

import json
import time
import unittest

from support import compose, create_game, is_initial_game, p95, wait_for, worker_events


class ServiceLevels(unittest.TestCase):
    def test_correct_reads_and_latency(self):
        game = create_game()["game_id"]
        times = []
        for _ in range(100):
            try:
                # curl measures HTTP time inside API, excluding docker exec overhead.
                raw = compose("exec", "-T", "game-api", "curl", "-sS", "--max-time", "5",
                              "-w", "\n%{http_code} %{time_total}", f"http://127.0.0.1:8000/games/{game}")
                body, metrics = raw.rsplit("\n", 1)
                status, elapsed = metrics.split()
                if status == "200" and is_initial_game(json.loads(body), game):
                    times.append(float(elapsed))
            except (RuntimeError, ValueError):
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
