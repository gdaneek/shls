"""Проверяет разрешённые и запрещённые TCP-соединения между контейнерами по их IP-адресам.
Отличает блокировку firewall от отсутствия маршрута и проверяет рост DROP-счётчика.
Режим FIREWALL=off проверяет ожидаемую связность без проектных правил.
"""

import os
import re
import unittest

from concurrent.futures import ThreadPoolExecutor

from support import compose, inspect, kubectl, run, worker_uids

PG, PG2, REDIS = "10.10.2.3", "10.10.2.5", "10.10.2.4"
NODES = ("10.10.1.9", "10.10.1.10")
PROXIES = {"haproxy": "10.10.1.8", "haproxy-backup": "10.10.1.13"}
API, CONTROL = "10.43.0.80", "10.10.7.2"
NOTIFICATIONS, POD_LOGS = "10.10.5.3", "10.10.5.4"
MONGODB, OPENSEARCH = "10.10.6.3", "10.10.6.4"
BROKERS = {"rabbitmq": "10.10.3.3", "rabbitmq-2": "10.10.3.5", "rabbitmq-3": "10.10.3.6"}


def probe(service, ip, port):
    if service in PROXIES or service == "prometheus":
        command = f'nc -nzv -w 3 {ip} {port} 2>&1; echo "code=$?"'
        if service in PROXIES and port == 30081:
            # BusyBox nc exits silently on both refusal and timeout.
            command = f'wget -T 3 -O /dev/null http://{ip}:{port}/ 2>&1; echo "code=$?"'
        output = compose("exec", "-T", service, "sh", "-c", command)
    else:
        command = f"timeout 3 bash -c 'exec 3<>/dev/tcp/{ip}/{port}' 2>&1; echo \"code=$?\""
        if service.startswith(("game-api-", "frontend-", "event-worker-")):
            container = ["-c", "nginx"] if service.startswith("frontend-") else []
            output = kubectl("exec", service, *container, "--", "bash", "-c", command)
        else:
            output = compose("exec", "-T", service, "bash", "-c", command)
    code = output.rsplit("code=", 1)[-1].strip()
    if code == "0":
        return "OPEN"
    if code == "124" or "timed out" in output.lower():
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
    @classmethod
    def setUpClass(cls):
        cls.frontends = kubectl("get", "pods", "-l", "app=frontend",
                                "-o", "jsonpath={.items[*].metadata.name}").split()
        cls.workers = list(worker_uids())
        if len(cls.frontends) != 2 or len(cls.workers) != 2:
            raise RuntimeError("expected two frontends and two ready workers")

    def check_pairs(self, pairs, expected):
        with ThreadPoolExecutor(max_workers=5) as pool:
            jobs = [(pair, pool.submit(probe, *pair)) for pair in pairs]
            for (service, ip, port), job in jobs:
                with self.subTest(source=service, destination=f"{ip}:{port}"):
                    actual = job.result()
                    self.assertIn(actual, expected if isinstance(expected, tuple) else (expected,))
                    print(f"PASS {service} -> {ip}:{port} {actual}", flush=True)

    def test_allowed_connections(self):
        pairs = [("postgres", PG2, 5432), ("postgres-standby", PG, 5432)]
        pairs += [(proxy, node, port) for proxy in PROXIES for node in NODES for port in (30080, 30082)]
        pairs += [("prometheus", node, port) for node in NODES for port in (30081, 30083)]
        for pod in self.frontends:
            pairs += [(pod, API, 8000), (pod, REDIS, 6379)]
        for pod in ("game-api-0", "game-api-1"):
            pairs += [(pod, PG, 5432), (pod, PG2, 5432), (pod, REDIS, 6379)]
            pairs += [(pod, ip, 5672) for ip in BROKERS.values()]
        pairs += [(pod, ip, 5672) for pod in self.workers for ip in BROKERS.values()]
        pairs += [(source, ip, port) for source in BROKERS for name, ip in BROKERS.items()
                  if source != name for port in (4369, 25672)]
        self.check_pairs(pairs, "OPEN")
        for proxy in PROXIES.values():
            metrics = compose("exec", "-T", "prometheus", "wget", "-qO-", f"http://{proxy}:8405/metrics")
            for server in ("frontend-a", "frontend-b"):
                self.assertIn(f'haproxy_server_status{{proxy="replicas",server="{server}",state="UP"}} 1',
                              metrics.splitlines())

    def test_security_networks(self):
        # The setup job uses Graylog's network namespace and the loopback API.
        state = inspect("graylog-setup")["State"]
        self.assertEqual((state["Status"], state["ExitCode"]), ("exited", 0))
        self.check_pairs([("graylog", NOTIFICATIONS, 8080), ("graylog", MONGODB, 27017),
                          ("graylog", OPENSEARCH, 9200),
                          ("prometheus", "10.10.5.2", 9833),
                          ("prometheus", "10.10.4.13", 9216),
                          ("prometheus", "10.10.4.14", 9114)], "OPEN")
        # Only the Docker daemon on the host may send logs to the forward listener.
        expected = "FILTERED" if os.environ.get("FIREWALL", "on") == "on" else "OPEN"
        self.check_pairs([("graylog", POD_LOGS, 24224), ("mongodb", OPENSEARCH, 9200),
                          ("prometheus", "10.10.5.2", 9000)], expected)

    def test_pod_isolation(self):
        # K3s rejects these connections even when the bridge firewall is off.
        pairs = []
        for pod in ("game-api-0", "game-api-1"):
            pairs += [(pod, CONTROL, 6443), (pod, BROKERS["rabbitmq"], 4369)]
        for pod in self.frontends:
            pairs += [(pod, PG, 5432), (pod, PG2, 5432), (pod, BROKERS["rabbitmq"], 5672)]
        for pod in self.workers:
            pairs += [(pod, PG, 5432), (pod, PG2, 5432), (pod, REDIS, 6379),
                      (pod, API, 8000), (pod, BROKERS["rabbitmq"], 25672)]
        self.check_pairs(pairs, ("REFUSED", "FILTERED"))

    def test_denied_connections(self):
        pairs = [("redis", PG, 5432), ("postgres", REDIS, 6379), ("postgres-standby", REDIS, 6379)]
        firewall = os.environ.get("FIREWALL", "on")
        self.assertIn(firewall, {"on", "off"})
        # HAProxy must not bypass Nginx by using the API metrics port.
        bypass = [(proxy, node, 30081) for proxy in PROXIES for node in NODES]
        if firewall == "on":
            pairs += bypass
        else:
            self.check_pairs(bypass, ("REFUSED", "FILTERED"))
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
            ("rabbitmq", PG, 5432),
            ("rabbitmq-2", PG, 5432), ("rabbitmq-3", REDIS, 6379),
            ("redis", BROKERS["rabbitmq"], 5672), ("postgres", NODES[0], 30080),
        ]
        self.check_pairs(pairs, "UNREACHABLE")

if __name__ == "__main__":
    unittest.main(verbosity=2)
