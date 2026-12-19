"""Проверяет раздачу статики или чтение партии через HAProxy и два frontend-пода."""

import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import http.client
import json
import math
from pathlib import Path
import re
import sys
import time
import uuid

from support import client_tls, player_access_key


CLIENTS = 4
READS_PER_CLIENT = 30
PAUSE = 0.2
INITIAL_BOARD = [".b.b.b.b", "b.b.b.b.", ".b.b.b.b", "........",
                 "........", "w.w.w.w.", ".w.w.w.w", "w.w.w.w."]


def request(port, method, path, status, token=None):
    headers = {"X-Player-Token": token} if token else {}
    if method == "POST":
        headers["Authorization"] = f"Bearer {player_access_key()}"
    try:
        with closing(http.client.HTTPSConnection("127.0.0.1", port, timeout=3, context=client_tls())) as conn:
            conn.request(method, path, headers=headers)
            response = conn.getresponse()
            if response.status != status:
                raise RuntimeError(f"{method} HTTP {response.status}")
            return response.read(), response.getheader("X-Frontend-Pod", "")
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise RuntimeError(f"{method} failed ({type(error).__name__})") from None


def json_object(body):
    try:
        value = json.loads(body)
    except ValueError:
        raise RuntimeError("invalid JSON") from None
    if not isinstance(value, dict):
        raise RuntimeError("expected a JSON object")
    return value


def read_batch(port, paths, validate, client):
    pods, errors, latencies = Counter(), Counter(), []
    for index in range(READS_PER_CLIENT):
        if index:
            time.sleep(PAUSE)
        path = paths[(index + client) % len(paths)]
        start = time.monotonic()
        try:
            body, pod = request(port, "GET", path, 200)
            elapsed = time.monotonic() - start
            validate(path, body)
            if not re.fullmatch(r"frontend-[a-z0-9-]+", pod):
                raise RuntimeError("missing or invalid X-Frontend-Pod")
            pods[pod] += 1
            latencies.append(elapsed)
        except RuntimeError as error:
            errors[str(error)] += 1
    return pods, errors, latencies


def measure(port, scenario, paths, validate):
    pods, errors, latencies = Counter(), Counter(), []
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
        clients = [pool.submit(read_batch, port, paths, validate, i) for i in range(CLIENTS)]
        for client in clients:
            counts, failures, times = client.result()
            pods.update(counts)
            errors.update(failures)
            latencies.extend(times)
    elapsed = time.monotonic() - start
    requests = CLIENTS * READS_PER_CLIENT
    p95 = sorted(latencies)[math.ceil(0.95 * len(latencies)) - 1] if latencies else None
    print(json.dumps(dict(scenario=scenario, requests=requests, clients=CLIENTS, successes=len(latencies),
                          errors=sum(errors.values()), error_counts=errors, reads_by_pod=pods,
                          elapsed_s=round(elapsed, 3), rps=round(requests / elapsed, 2),
                          p95_ms=round(p95 * 1000, 2) if p95 is not None else None)))
    return len(latencies) == requests and len(pods) == 2


def static(port):
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    css = (frontend / "style.css").read_bytes()
    for font in (frontend / "fonts").glob("*.woff2"):
        data = b"data:font/woff2;base64," + base64.b64encode(font.read_bytes())
        css = css.replace(f"/fonts/{font.name}".encode(), data)
    expected = {
        "/": (frontend / "index.html").read_bytes(),
        "/app.js": (frontend / "app.js").read_bytes(),
        "/style.css": css,
    }

    def validate(path, body):
        if body != expected[path]:
            raise RuntimeError(f"unexpected content for {path}")

    return measure(port, "static", tuple(expected), validate)


def game(port):
    body, _ = request(port, "POST", "/api/games", 201)
    created = json_object(body)
    try:
        game_id = str(uuid.UUID(created["game_id"]))
        token = created["player_token"]
        if not isinstance(token, str) or not token:
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        raise RuntimeError("create returned invalid game credentials") from None

    path = f"/api/games/{game_id}"
    try:
        expected = dict(game_id=game_id, version=1, status="waiting", board=INITIAL_BOARD,
                        current_turn="white", winner=None)

        def validate(_, body):
            state = json_object(body)
            if any(key not in state or state[key] != value for key, value in expected.items()):
                raise RuntimeError("unexpected game state")

        return measure(port, "game", (path,), validate)
    finally:
        body, _ = request(port, "POST", path + "/finish", 200, token)
        closed = json_object(body)
        if closed.get("game_id") != game_id or closed.get("status") != "finished":
            raise RuntimeError("finish returned an unexpected game state")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18080, help="порт HAProxy на 127.0.0.1")
    parser.add_argument("--scenario", choices=("static", "game"), default="static",
                        help="статика frontend (по умолчанию) или чтение партии через Game API")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        client_tls()
        run = static if args.scenario == "static" else game
        return 0 if run(args.port) else 1
    except (OSError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
