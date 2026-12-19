"""Проверяет раздачу статики или чтение партии через HAProxy и две реплики Nginx."""

import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import re
import sys
import time

from support import ROOT, client_tls, create_probe_game, is_initial_game, measure_request, p95

CLIENTS = 4


def measure(url, scenario, paths, matches, reads):
    def read_batch(client):
        pods, errors, latencies = Counter(), Counter(), []
        for index in range(reads):
            if index:
                time.sleep(0.2)
            path = paths[(index + client) % len(paths)]
            start = time.monotonic()
            try:
                status, body, pod = measure_request(url + path, timeout=3)
                elapsed = time.monotonic() - start
                if status != 200:
                    raise RuntimeError(f"GET HTTP {status}")
                if not matches(path, body):
                    raise RuntimeError(f"unexpected content for {path}")
                if not re.fullmatch(r"frontend-[a-z0-9-]+", pod):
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


def static(url, reads):
    frontend = ROOT / "frontend"
    css = (frontend / "style.css").read_bytes()
    for font in (frontend / "fonts").glob("*.woff2"):
        data = b"data:font/woff2;base64," + base64.b64encode(font.read_bytes())
        css = css.replace(f"/fonts/{font.name}".encode(), data)
    expected = {"/": (frontend / "index.html").read_bytes(), "/app.js": (frontend / "app.js").read_bytes(),
                "/style.css": css}
    return measure(url, "static", tuple(expected), lambda path, body: body == expected[path], reads)


def game(url, reads):
    game_id, token = create_probe_game(url + "/api/games", timeout=3)
    path = f"/api/games/{game_id}"
    try:
        return measure(url, "game", (path,), lambda _, body: is_initial_game(json.loads(body), game_id), reads)
    finally:
        status, body, _ = measure_request(url + path + "/finish", "POST", token, timeout=3)
        closed = json.loads(body)
        if (status != 200 or not isinstance(closed, dict)
                or closed.get("game_id") != game_id or closed.get("status") != "finished"):
            raise RuntimeError(f"Cannot finish test game: HTTP {status}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000, help="порт HTTPS на 127.0.0.1")
    parser.add_argument("--reads", type=int, default=3, help="чтений на клиента, 30 для нагрузочной пробы")
    parser.add_argument("--scenario", choices=("static", "game"), default="static")
    args = parser.parse_args()
    if args.reads < 1:
        parser.error("--reads must be positive")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        client_tls()
        run = static if args.scenario == "static" else game
        return 0 if run(f"https://127.0.0.1:{args.port}", args.reads) else 1
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
