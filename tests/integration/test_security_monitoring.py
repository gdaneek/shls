"""Проверяет индекс Graylog и доставку уведомлений на учебном стенде T10."""

import base64
from contextlib import closing
from datetime import datetime, timezone
import http.client
import json
import os
import ssl
import unittest
from urllib.parse import urlsplit

from support import (DISRUPTIVE, ROOT, SERVICES, client_tls, compose, healthy,
                     kubectl, measure_request, public_url, run, stopped, wait_for)


def indexed_sources(field, query=None):
    url = urlsplit(os.getenv("GRAYLOG_URL", "https://localhost:" + os.getenv("GRAYLOG_PORT", "9000")))
    if url.scheme != "https":
        raise ValueError("GRAYLOG_URL must use HTTPS")
    password = os.getenv("GRAYLOG_ADMIN_PASSWORD")
    if not password and not os.getenv("GRAYLOG_URL"):
        password = (ROOT / ".local/security/graylog.password").read_text().strip()
    if not password:
        raise RuntimeError("Set GRAYLOG_ADMIN_PASSWORD for an external Graylog URL")
    auth = base64.b64encode(("admin:" + password).encode()).decode()
    ca = os.getenv("GRAYLOG_CA")
    context = ssl.create_default_context(cafile=ca) if ca else client_tls()
    payload = {
        "query": query or "_exists_:" + field,
        "timerange": {"type": "relative", "range": 0},
        "group_by": [{"field": field, "limit": 100}],
        "metrics": [{"function": "count"}],
    }
    headers = {"Accept": "application/json", "Content-Type": "application/json",
               "X-Requested-By": "integration", "Authorization": "Basic " + auth}
    with closing(http.client.HTTPSConnection(url.hostname, url.port, context=context, timeout=10)) as conn:
        conn.request("POST", "/api/search/aggregate", json.dumps(payload), headers)
        response = conn.getresponse()
        if response.status != 200:
            raise AssertionError(f"Graylog search returned HTTP {response.status}: {response.reason}")
        return {name for name, count in json.load(response)["datarows"] if count > 0}


def hello_status():
    return measure_request(public_url().rstrip("/") + "/hello", timeout=15)[0]


@unittest.skipUnless(os.getenv("CHECKERS_SECURITY_MONITORING") == "1", "set CHECKERS_SECURITY_MONITORING=1")
class SecurityMonitoring(unittest.TestCase):
    def test_index_contains_logs_from_every_service(self):
        services = set(SERVICES) | {"prometheus", "grafana", "node-exporter",
                                    "postgres-exporter", "postgres-standby-exporter", "redis-exporter",
                                    "graylog", "mongodb", "opensearch", "notifications",
                                    "mongodb-exporter", "opensearch-exporter",
                                    "haproxy", "haproxy-backup", "keepalived", "keepalived-backup",
                                    "k3s", "k3s-a", "k3s-b", "pod-logs"}
        running = dict(line.split() for line in compose("ps", "--format", "{{.Service}} {{.Name}}").splitlines())
        self.assertFalse(services - running.keys(), f"missing running services: {services - running.keys()}")
        pods = set(kubectl("get", "pods", "-l", "app in (game-api,event-worker,frontend)",
                           "--field-selector=status.phase=Running", "--no-headers",
                           "-o", "custom-columns=NAME:.metadata.name").splitlines())
        for app in ("game-api", "event-worker", "frontend"):
            self.assertEqual(sum(name.startswith(app + "-") for name in pods), 2, app)
        hello_status()
        # A GET gives the receiver a log entry without creating an alert.
        probe = run("docker", "compose", "exec", "-T", "notifications", "wget", "-S", "-O", "/dev/null",
                    "http://127.0.0.1:8080/alert", check=False)
        self.assertIn("405", probe.stderr)

        def all_sources_present():
            expected = pods | {running[name] for name in services - {"notifications"}}
            missing = expected - indexed_sources("application_name")
            # Nginx sends its own receipts as RFC 3164 with its hostname in source.
            if "notifications" not in indexed_sources("source"):
                missing.add("notifications")
            if not pods.intersection(indexed_sources("application_name", "http_event:http_access")):
                missing.add("Nginx access JSON")
            if missing:
                raise RuntimeError("no indexed logs for: " + ", ".join(sorted(missing)))
            return True

        wait_for(all_sources_present, seconds=90, interval=3)

    @DISRUPTIVE
    def test_failure_and_quota_deliver_notifications(self):
        self.assertTrue(healthy("game-api"))
        started = datetime.now(timezone.utc).isoformat()
        with stopped("game-api"):
            def upstream_unavailable():
                status = hello_status()
                if status == 429:  # A previous demo may have used the client's quota.
                    return False
                self.assertIn(status, (502, 503, 504))
                return True

            wait_for(upstream_unavailable, seconds=75, interval=5)
        wait_for(lambda: healthy("game-api"), seconds=60)
        for _ in range(11):
            if hello_status() == 429:
                break
        else:
            self.fail("WAF did not return HTTP 429")

        def both_delivered():
            lines = compose("logs", "--no-log-prefix", "--since", started, "notifications").splitlines()
            delivered = {tuple(line.split()[-3:]) for line in lines}
            return {("POST", "/alert", "204"), ("POST", "/warning", "204")} <= delivered

        wait_for(both_delivered, seconds=180, interval=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
