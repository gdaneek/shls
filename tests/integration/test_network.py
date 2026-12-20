"""Проверяет разрешённые и запрещённые TCP-соединения между контейнерами по их IP-адресам.
Отличает блокировку firewall от отсутствия маршрута и проверяет рост DROP-счётчика.
Режим FIREWALL=off проверяет ожидаемую связность без проектных правил.
"""

import os
import re
import unittest

from concurrent.futures import ThreadPoolExecutor

from support import api_exec, compose, inspect, run

PG, PG2, REDIS = "10.10.2.3", "10.10.2.5", "10.10.2.4"
NODE, NODE_DATA, NODE_MSG = "10.10.1.4", "10.10.2.2", "10.10.3.2"
FRONTEND = "10.10.1.3"
NOTIFICATIONS, POD_LOGS = "10.10.5.3", "10.10.5.4"
MONGODB, OPENSEARCH = "10.10.6.3", "10.10.6.4"
BROKERS = {"rabbitmq": "10.10.3.3", "rabbitmq-2": "10.10.3.5", "rabbitmq-3": "10.10.3.6"}


def probe(service, ip, port):
    if service == "frontend":
        command = f'timeout 3 nc -z -v -w 5 {ip} {port} 2>&1; echo "code=$?"'
        output = compose("exec", "-T", service, "sh", "-c", command)
    else:
        command = f"timeout 3 bash -c 'exec 3<>/dev/tcp/{ip}/{port}' 2>&1; echo \"code=$?\""
        if service.startswith("game-api-"):
            output = api_exec("bash", "-c", command, pod=service)
        else:
            output = compose("exec", "-T", service, "bash", "-c", command)
    code = output.rsplit("code=", 1)[-1].strip()
    if code == "0":
        return "OPEN"
    if code == "124":
        return "FILTERED"
    if "unreachable" in output.lower():
        return "UNREACHABLE"
    if "refused" in output.lower():
        return "REFUSED"
    return f"ERROR({output})"


def drop_counter():
    result = run("sudo", "-n", "nft", "list", "table", "bridge", "mini_checkers", check=False)
    if result.returncode:
        return None
    match = re.search(r"counter packets (\d+).*DENY everything else", result.stdout)
    return int(match.group(1)) if match else None


class Network(unittest.TestCase):
    def check_pairs(self, pairs, expected):
        with ThreadPoolExecutor(max_workers=5) as pool:
            jobs = [(pair, pool.submit(probe, *pair)) for pair in pairs]
            for (service, ip, port), job in jobs:
                with self.subTest(source=service, destination=f"{ip}:{port}"):
                    actual = job.result()
                    self.assertEqual(actual, expected)
                    print(f"PASS {service} -> {ip}:{port} {actual}", flush=True)

    def test_allowed_connections(self):
        pairs = [("frontend", "10.10.1.8", 8080), ("postgres", PG2, 5432), ("postgres-standby", PG, 5432)]
        for pod in ("game-api-0", "game-api-1"):
            pairs += [(pod, PG, 5432), (pod, PG2, 5432), (pod, REDIS, 6379)]
            pairs += [(pod, ip, 5672) for ip in BROKERS.values()]
        pairs += [("event-worker", ip, 5672) for ip in BROKERS.values()]
        pairs += [(source, ip, port) for source in BROKERS for name, ip in BROKERS.items()
                  if source != name for port in (4369, 25672)]
        self.check_pairs(pairs, "OPEN")
        # Each UP backend has passed HAProxy's TLS and HTTP readiness checks.
        metrics = compose("exec", "-T", "prometheus", "wget", "-qO-", "http://10.10.1.8:8405/metrics")
        for pod in ("game-api-0", "game-api-1"):
            self.assertIn(f'haproxy_server_status{{proxy="replicas",server="{pod}",state="UP"}} 1',
                          metrics.splitlines())

    def test_security_networks(self):
        # The setup job uses Graylog's network namespace and the loopback API.
        state = inspect("graylog-setup")["State"]
        self.assertEqual((state["Status"], state["ExitCode"]), ("exited", 0))
        self.check_pairs([("graylog", NOTIFICATIONS, 8080), ("graylog", MONGODB, 27017),
                          ("graylog", OPENSEARCH, 9200)], "OPEN")
        # Only the Docker daemon on the host may send logs to the forward listener.
        expected = "FILTERED" if os.environ.get("FIREWALL", "on") == "on" else "OPEN"
        self.check_pairs([("graylog", POD_LOGS, 24224), ("mongodb", OPENSEARCH, 9200)], expected)

    def test_pod_isolation(self):
        # K3s rejects these connections even when the bridge firewall is off.
        for pod in ("game-api-0", "game-api-1"):
            self.check_pairs([(pod, FRONTEND, 8080), (pod, BROKERS["rabbitmq"], 4369)], "REFUSED")

    def test_denied_connections(self):
        pairs = [
            ("frontend", NODE, 6443), ("event-worker", NODE_MSG, 6443),
            ("redis", PG, 5432), ("postgres", REDIS, 6379),
            ("postgres", NODE_DATA, 6443), ("postgres-standby", REDIS, 6379),
        ]
        pairs += [("event-worker", ip, port) for ip in BROKERS.values() for port in (4369, 25672)]
        firewall = os.environ.get("FIREWALL", "on")
        self.assertIn(firewall, {"on", "off"})
        if firewall == "on":
            pairs += [("frontend", NODE, port) for port in (30080, 30081)]
        else:
            self.check_pairs([("frontend", NODE, port) for port in (30080, 30081)], "REFUSED")
        before = drop_counter() if firewall == "on" else None
        self.check_pairs(pairs, "FILTERED" if firewall == "on" else "OPEN")
        after = drop_counter() if firewall == "on" else None
        if before is not None and after is not None:
            self.assertGreater(after, before, "project firewall drop counter did not increase")
            print(f"PASS firewall DROP counter: {before} -> {after}", flush=True)
        elif firewall == "on":
            print("INFO firewall counter unavailable (requires sudo nft)", flush=True)

    def test_segment_isolation(self):
        pairs = [
            ("event-worker", PG, 5432), ("event-worker", PG2, 5432),
            ("event-worker", REDIS, 6379), ("rabbitmq", PG, 5432),
            ("rabbitmq-2", PG, 5432), ("rabbitmq-3", REDIS, 6379),
            ("redis", BROKERS["rabbitmq"], 5672), ("postgres", FRONTEND, 8080),
        ]
        self.check_pairs(pairs, "UNREACHABLE")

if __name__ == "__main__":
    unittest.main(verbosity=2)
