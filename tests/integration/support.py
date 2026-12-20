"""Общие функции для обращения к Docker Compose, API, базе данных и очереди.
Помогают создавать тестовые партии, ждать восстановления и возвращать остановленные контейнеры.
"""

from contextlib import closing, contextmanager
from functools import lru_cache
from http.client import HTTPSConnection, HTTPException
import json
from math import ceil
import os
from pathlib import Path
import re
import signal
import ssl
import subprocess
import time
import unittest
from urllib.parse import urlsplit
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
SERVICES = (
    "postgres", "postgres-standby",
    "redis", "rabbitmq", "rabbitmq-2", "rabbitmq-3",
)
API_CURL = ("curl", "--cacert", "/etc/mini-checkers/tls/ca.crt", "--resolve", "game-api:8000:127.0.0.1")
BROKERS = ("rabbitmq", "rabbitmq-2", "rabbitmq-3")
TOKEN_PATTERN = re.compile(r'[a-f0-9]{64}|"(?:player_token|access_token|token_hash)"\s*:', re.I)
DISRUPTIVE = unittest.skipUnless(
    os.environ.get("CHECKERS_DISRUPTIVE") == "1", "set CHECKERS_DISRUPTIVE=1 on a demo stack")


def is_initial_game(state, game_id):
    expected = dict(game_id=game_id, status="waiting", version=1, current_turn="white", winner=None,
                    board=[".b.b.b.b", "b.b.b.b.", ".b.b.b.b", "........",
                           "........", "w.w.w.w.", ".w.w.w.w", "w.w.w.w."])
    return isinstance(state, dict) and all(k in state and state[k] == v for k, v in expected.items())


def p95(samples):
    return sorted(samples)[ceil(len(samples) * 0.95) - 1] if samples else None


def measure_request(url, method="GET", token=None, timeout=2, pod_header="X-API-Pod"):
    """Direct HTTPS only. No environment proxies or redirects with credentials."""
    target = urlsplit(url)
    if target.scheme != "https" or not target.hostname or target.username is not None:
        raise RuntimeError("Expected an HTTPS URL without credentials")
    headers = {"Authorization": f"Bearer {player_access_key()}"} if method == "POST" else {}
    if token:
        headers["X-Player-Token"] = token
    try:
        with closing(HTTPSConnection(target.netloc, timeout=timeout, context=client_tls())) as conn:
            conn.request(method, target.path, headers=headers)
            response = conn.getresponse()
            return response.status, response.read(), response.getheader(pod_header, "")
    except (OSError, HTTPException, ValueError) as error:
        raise RuntimeError(f"{method} failed ({type(error).__name__})") from None


def create_probe_game(url, timeout=2):
    status, body, _ = measure_request(url, "POST", timeout=timeout)
    if status != 201:
        raise RuntimeError(f"Cannot create game: HTTP {status}")
    try:
        created = json.loads(body)
        game_id, token = str(UUID(created["game_id"])), created["player_token"]
        if not isinstance(token, str) or not token:
            raise ValueError
        return game_id, token
    except (AttributeError, KeyError, TypeError, ValueError):
        raise RuntimeError("Invalid game credentials") from None


def run(*args, input_text=None, timeout=30, check=True, env=None):
    try:
        result = subprocess.run(
            args, cwd=ROOT, input=input_text, text=True, capture_output=True,
            timeout=timeout, check=False, env=None if env is None else os.environ | env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"command timed out after {timeout}s: {args[0]}") from None
    if check and result.returncode:
        # Do not print command arguments: API requests may contain player tokens.
        raise RuntimeError(f"{args[0]} failed with exit code {result.returncode}: {result.stderr.strip()}")
    return result


def compose(*args, **kwargs):
    return run("docker", "compose", *args, **kwargs).stdout.strip()


def kubectl(*args, **kwargs):
    return compose("exec", "-T", "k3s", "kubectl", *args, **kwargs)


def api_exec(*args, pod="game-api-0", **kwargs):
    return kubectl("exec", "-i", pod, "--", *args, **kwargs)


def api_pods(app="game-api"):
    return json.loads(kubectl("get", "pods", "-l", f"app={app}", "-o", "json"))["items"]


def ready_uids(app):
    return {pod["metadata"]["name"]: pod["metadata"]["uid"] for pod in api_pods(app)
            if "deletionTimestamp" not in pod["metadata"]
            and any(c["type"] == "Ready" and c["status"] == "True"
                    for c in pod["status"].get("conditions", []))}


def ready_api_uids():
    return ready_uids("game-api")


def worker_uids():
    return ready_uids("event-worker")


def public_url():
    return os.getenv("FRONTEND_URL", "https://10.10.1.20:" + os.getenv("API_PORT", "8000")).rstrip("/")


def container_id(service):
    result = compose("ps", "-aq", service)
    if not result:
        raise RuntimeError(f"{service} container does not exist")
    return result


def primary():
    return run(str(ROOT / "infra/postgres/postgres-primary.sh")).stdout.strip()


def sql(query, database="mini_checkers", node=None):
    return compose(
        "exec", "-T", node or primary(), "psql", "-X", "-v", "ON_ERROR_STOP=1",
        "-U", "mini_checkers", "-d", database, "-tAc", query,
    )


def redis(*args, user="api"):
    password = {"api": "REDIS_API_PASSWORD", "exporter": "REDIS_EXPORTER_PASSWORD",
                "maintenance": "REDIS_MAINTENANCE_PASSWORD"}[user]
    return compose("exec", "-T", "redis", "sh", "-c",
                   f'REDISCLI_AUTH="${password}" exec redis-cli --user "$@"',
                   "redis-cli", user, *map(str, args))


@lru_cache(maxsize=1)
def client_tls():
    return ssl.create_default_context(cafile=os.environ.get("CHECKERS_CA_FILE", ROOT / ".local/tls/ca.crt"))


def player_access_key():
    key = os.environ.get("CHECKERS_ACCESS_TOKEN", "")
    if len(key) != 64 or any(ch not in "0123456789abcdef" for ch in key):
        raise RuntimeError("Set CHECKERS_ACCESS_TOKEN to the access key of a test player")
    return key


def request(method, path, token=None, body=None, *, access=None, via_frontend=False, pod="game-api-0"):
    if via_frontend:
        args = ["curl", "--noproxy", "*", "--cacert", os.getenv("CHECKERS_CA_FILE", ROOT / ".local/tls/ca.crt"),
                f"{public_url()}/api{path}"]
    else:
        args = [*API_CURL, f"https://game-api:8000{path}"]
    args += ["-sS", "--max-time", "8", "-X", method, "-D", "-"]
    headers = []
    if access is None and method != "GET":
        access = player_access_key()
    if access:
        headers.append(f"Authorization: Bearer {access}")
    if token:
        headers.append(f"X-Player-Token: {token}")
    if headers:
        args += ["-H", "@-"]
    if body is not None:
        args += ["-H", "Content-Type: application/json", "--data", json.dumps(body)]
    data = "\n".join(headers) + "\n"
    raw = run(*args, input_text=data).stdout if via_frontend else api_exec(*args, pod=pod, input_text=data)
    raw = raw.replace("\r\n", "\n")
    head, payload = raw.split("\n\n", 1)
    lines = head.splitlines()
    status = int(lines[0].split()[1])
    headers = dict(line.split(":", 1) for line in lines[1:] if ":" in line)
    if via_frontend and status >= 500:
        raise RuntimeError(f"Frontend returned HTTP {status}")
    return status, {key.lower(): value.strip() for key, value in headers.items()}, json.loads(payload)


def wait_for(predicate, seconds=15, interval=0.5):
    deadline = time.monotonic() + seconds
    error = None
    while True:
        try:
            value = predicate()
            if value and time.monotonic() <= deadline:
                return value
        except RuntimeError as caught:
            error = caught
        if time.monotonic() >= deadline:
            raise AssertionError(f"condition did not become true within {seconds}s") from error
        time.sleep(interval)


def worker_events(game, event_type=None):
    lines = kubectl("logs", "-l", "app=event-worker", "--tail=-1").splitlines()
    events = [json.loads(line) for line in lines if game in line and line.startswith("{")]
    return [event for event in events if event.get("msg") == "event processed"
            and (event_type is None or event.get("event_type") == event_type)]


def create_game():
    status, _, state = request("POST", "/games")
    if status != 201:
        raise AssertionError(f"creating test game returned HTTP {status}")
    return state


def joined_game():
    white = create_game()
    game = white["game_id"]
    status, _, black = request("POST", f"/games/{game}/join")
    if status != 200:
        raise AssertionError(f"joining test game returned HTTP {status}")
    return game, white["player_token"], black["player_token"]


def outbox_empty(game):
    return sql(f"SELECT count(*) FROM outbox_events WHERE game_id = '{game}'") == "0"


def queue(node="rabbitmq"):
    queues = json.loads(compose("exec", "-T", node, "rabbitmqctl", "-q", "list_queues",
                               "--online", "--timeout", "5", "name", "type", "leader",
                               "members", "online", "messages", "--formatter", "json"))
    for item in queues:
        if item["name"] == "game.events.quorum":
            return item
    raise RuntimeError("game.events.quorum is not online")


def inspect(service):
    return json.loads(run("docker", "inspect", container_id(service)).stdout)[0]


def healthy(service):
    if service in ("game-api", "event-worker", "frontend"):
        return len(ready_uids(service)) == 2
    state = inspect(service)["State"]
    return state["Running"] and state["Health"]["Status"] == "healthy"


@contextmanager
def interruptible():
    # Make SIGTERM unwind finally blocks just like Ctrl-C.
    def terminate(signum, frame):
        raise KeyboardInterrupt(f"signal {signum}")
    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


@contextmanager
def stopped(*services):
    if services in (("game-api",), ("event-worker",)):
        app = services[0]
        resource = "statefulset/game-api" if app == "game-api" else "deployment/event-worker"
        with interruptible():
            try:
                kubectl("scale", resource, "--replicas=0")
                wait_for(lambda: not api_pods(app), seconds=45)
                yield
            finally:
                kubectl("scale", resource, "--replicas=2")
                wait_for(lambda: healthy(app), seconds=60)
        return
    ids = [container_id(service) for service in services]
    with interruptible():
        try:
            compose("stop", *services, timeout=90)
            yield
        finally:
            # Starting exact IDs cannot revive deliberately failed dependencies.
            run("docker", "start", *ids, timeout=90)


@contextmanager
def crashed(service):
    before = inspect(service)
    policy = before["HostConfig"]["RestartPolicy"]
    restart = policy["Name"]
    if restart == "on-failure" and policy["MaximumRetryCount"]:
        restart += f':{policy["MaximumRetryCount"]}'
    with interruptible():
        try:
            run("docker", "update", "--restart=no", before["Id"])
            compose("kill", "-s", "SIGKILL", service)
            state = inspect(service)["State"]
            assert not state["Running"] and state["ExitCode"] == 137
            yield
        finally:
            try:
                run("docker", "start", before["Id"], timeout=90)
            finally:
                run("docker", "update", f"--restart={restart}", before["Id"])


def game_events(game, expected):
    # Two consumers log independently and redelivery may repeat an event ID.
    def delivered():
        events = {event["event_id"]: event for event in worker_events(game)}
        return list(events.values()) if len(events) >= expected else None

    return wait_for(delivered)
