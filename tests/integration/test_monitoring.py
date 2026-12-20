"""Проверяет метрики всего стенда через источник данных Prometheus в Grafana."""

import base64
from collections import defaultdict
from contextlib import closing
import http.client
import json
import os
import unittest
from urllib.parse import urlencode

from support import client_tls, compose


@unittest.skipUnless(os.getenv("CHECKERS_MONITORING") == "1", "set CHECKERS_MONITORING=1 on the monitoring stack")
class Monitoring(unittest.TestCase):
    def test_grafana_reads_metrics_from_all_services(self):
        targets = {"prometheus": 1, "grafana": 1, "linux": 1, "nginx": 2,
                   "postgres": 2, "redis": 1, "rabbitmq": 3, "game-api": 2,
                   "haproxy": 2, "k3s": 1, "graylog": 1, "mongodb": 1, "opensearch": 1}
        series = {
            ("linux", "node_memory_MemTotal_bytes"): 1,
            ("rabbitmq", "rabbitmq_process_resident_memory_bytes"): 3,
            ("graylog", "gl_journal_entries_uncommitted"): 1,
            ("opensearch", "elasticsearch_cluster_health_number_of_nodes"): 1,
            ("game-api", "mini_checkers_games_created_total"): 2,
            ("game-api", "mini_checkers_moves_total"): 2,
            ("game-api", "mini_checkers_game_reads_total"): 4,
        }
        names = [name for _, name in series]
        names += ["up", "pg_up", "pg_replication_is_replica", "redis_up", "nginx_up",
                  "mongodb_up", "elasticsearch_clusterinfo_up"]
        query = ('{__name__=~"' + "|".join(names) + '"} or '
                 'mongodb_ss_connections{conn_type="current"} or '
                 'elasticsearch_jvm_memory_used_bytes{area="heap"} or '
                 'haproxy_server_status{proxy="replicas",state="UP"}')
        # Only count the last two scrape intervals. A preserved volume may
        # still contain samples from addresses retired during deployment.
        path = "/api/datasources/proxy/uid/prometheus/api/v1/query?" + urlencode(
            {"query": query, "lookback_delta": "30s"})
        password = os.getenv("GRAFANA_ADMIN_PASSWORD") or compose(
            "exec", "-T", "grafana", "printenv", "GF_SECURITY_ADMIN_PASSWORD")
        auth = base64.b64encode(("admin:" + password).encode()).decode()
        port = int(os.getenv("GRAFANA_PORT", 3000))
        with closing(http.client.HTTPSConnection("127.0.0.1", port, timeout=10, context=client_tls())) as conn:
            conn.request("GET", "/api/dashboards/uid/mini-checkers", headers={"Authorization": "Basic " + auth})
            dashboard = conn.getresponse()
            self.assertEqual(dashboard.status, 200, dashboard.reason)
            config = json.load(dashboard)["dashboard"]
            self.assertEqual(config["time"]["from"], "now-7d")
            metrics = {target["expr"].split("{")[0] for panel in config["panels"] for target in panel["targets"]}
            self.assertTrue({"gl_journal_entries_uncommitted", "mongodb_ss_connections",
                             "elasticsearch_jvm_memory_used_bytes"} <= metrics)
            conn.request("GET", path, headers={"Authorization": "Basic " + auth})
            response = conn.getresponse()
            self.assertEqual(response.status, 200, response.reason)
            result = json.load(response)

        self.assertEqual(result["status"], "success")
        samples = defaultdict(list)
        pods, servers = set(), set()
        for item in result["data"]["result"]:
            labels = item["metric"]
            if labels["job"] == "game-api" and labels["__name__"] == "up":
                pods.add(labels["instance"])
            if labels["__name__"] == "haproxy_server_status":
                servers.add(labels["server"])
            samples[labels["job"], labels["__name__"]].append(float(item["value"][1]))
        for job, count in targets.items():
            self.assertEqual(samples[job, "up"], [1] * count, job)
        for job, metric in [("postgres", "pg_up"), ("redis", "redis_up"), ("nginx", "nginx_up"),
                            ("mongodb", "mongodb_up"), ("opensearch", "elasticsearch_clusterinfo_up")]:
            self.assertEqual(samples[job, metric], [1] * targets[job], metric)
        self.assertGreater(sum(samples["mongodb", "mongodb_ss_connections"]), 0)
        self.assertGreater(sum(samples["opensearch", "elasticsearch_jvm_memory_used_bytes"]), 0)
        self.assertEqual(sorted(samples["postgres", "pg_replication_is_replica"]), [0, 1])
        self.assertEqual(pods, {"10.10.1.9:30081", "10.10.1.10:30081"})
        self.assertEqual(servers, {"frontend-a", "frontend-b"})
        self.assertEqual(samples["haproxy", "haproxy_server_status"], [1] * 4)
        for key, count in series.items():
            self.assertEqual(len(samples[key]), count, key)
            self.assertTrue(all(value >= 0 for value in samples[key]), key)


if __name__ == "__main__":
    unittest.main(verbosity=2)
