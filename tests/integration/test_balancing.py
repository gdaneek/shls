"""Проверяет балансировку запросов через HAProxy между двумя Nginx."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import sys
import time

from support import client_tls, create_probe_game, is_initial_game, measure_request, p95, public_url

CLIENTS = 4


def measure(url, scenario, matches, reads):
    def read_batch(_):
        pods, errors, latencies = Counter(), Counter(), []
        for index in range(reads):
            if index:
                time.sleep(0.2)
            start = time.monotonic()
            try:
                status, body, pod = measure_request(url, timeout=3, pod_header="X-Frontend-Pod")
                elapsed = time.monotonic() - start
                if status != 200:
                    raise RuntimeError(f"GET HTTP {status}")
                if not matches(json.loads(body)):
                    raise RuntimeError(f"unexpected {scenario} response")
                if not pod.startswith("frontend-"):
                    raise RuntimeError("missing or invalid X-Frontend-Pod")
                pods[pod] += 1
                latencies.append(elapsed)
            except ValueError:
                errors["invalid JSON"] += 1
            except RuntimeError as error:
                errors[str(error)] += 1
        return pods, errors, latencies

    start = time.monotonic()
    pods, errors, latencies = Counter(), Counter(), []
    with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
        for counts, failures, times in pool.map(read_batch, range(CLIENTS)):
            pods.update(counts)
            errors.update(failures)
            latencies.extend(times)
    elapsed = time.monotonic() - start
    requests = CLIENTS * reads
    print(json.dumps(dict(scenario=scenario, requests=requests, clients=CLIENTS, successes=len(latencies),
                          errors=sum(errors.values()), error_counts=errors, reads_by_pod=pods,
                          elapsed_s=round(elapsed, 3), rps=round(requests / elapsed, 2),
                          p95_ms=round(p95(latencies) * 1000, 2) if latencies else None)))
    return len(latencies) == requests and len(pods) == 2


def hello(url, reads):
    return measure(url + "/api/hello", "hello", lambda body: body == {"message": "hello-world"}, reads)


def game(url, reads):
    game_id, token = create_probe_game(url + "/api/games", timeout=3)
    path = f"/api/games/{game_id}"
    try:
        return measure(url + path, "game", lambda body: is_initial_game(body, game_id), reads)
    finally:
        status, body, _ = measure_request(url + path + "/finish", "POST", token, timeout=3)
        closed = json.loads(body)
        if (status != 200 or not isinstance(closed, dict)
                or closed.get("game_id") != game_id or closed.get("status") != "finished"):
            raise RuntimeError(f"Cannot finish test game: HTTP {status}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000, help="порт HTTPS виртуального адреса")
    parser.add_argument("--reads", type=int, default=3, help="чтений на клиента, учитывайте лимит WAF")
    parser.add_argument("--scenario", choices=("hello", "game"), default="hello")
    args = parser.parse_args()
    if args.reads < 1:
        parser.error("--reads must be positive")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        client_tls()
        run = hello if args.scenario == "hello" else game
        return 0 if run(f"{public_url().rsplit(':', 1)[0]}:{args.port}", args.reads) else 1
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
