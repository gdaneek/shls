#!/usr/bin/env python3
"""Configure the project's syslog input and HTTP notifications in Graylog Open."""

import base64
import getpass
import http.client
import json
import os
from pathlib import Path
import ssl
import sys
from urllib.parse import urlsplit
from uuid import uuid4


DEFAULT_STREAM = "000000000000000000000001"
EVENTS_STREAM = "000000000000000000000002"
RULES = (
    ("alert", "Mini Checkers: upstream failure", "(502 OR 503 OR 504)", 3,
     "Game API is unavailable. Check HAProxy and the API pods."),
    ("warning", "Mini Checkers: WAF rate limit", "429", 2,
     "The WAF limited client requests. Check the client and path in the access log."),
)


class Graylog:
    def __init__(self):
        default_url = "https://localhost:" + os.getenv("GRAYLOG_PORT", "9000")
        url = urlsplit(os.getenv("GRAYLOG_URL", default_url))
        if url.scheme != "https" or not url.hostname:
            raise ValueError("GRAYLOG_URL must be an HTTPS URL")
        ca = Path(__file__).resolve().parents[2] / ".local/tls/ca.crt"
        self.http = http.client.HTTPSConnection(
            url.hostname, url.port, timeout=30,
            context=ssl.create_default_context(cafile=os.getenv("GRAYLOG_CA", ca)),
        )
        self.path = url.path.rstrip("/") + "/api"
        password = os.getenv("GRAYLOG_ADMIN_PASSWORD")
        if not password and not os.getenv("GRAYLOG_URL"):
            saved = ca.parents[1] / "security/graylog.password"
            if saved.is_file():
                password = saved.read_text().strip()
        if not password:
            password = getpass.getpass("Graylog admin password: ")
        token = base64.b64encode(f"admin:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}", "X-Requested-By": "mini-checkers",
                        "Content-Type": "application/json", "Accept": "application/json"}

    def request(self, method, path, data=None):
        body = None if data is None else json.dumps(data)
        self.http.request(method, self.path + path, body, self.headers)
        response = self.http.getresponse()
        content = response.read()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"{method} {path}: HTTP {response.status} {content.decode()}")
        return json.loads(content) if content else None

    def save(self, path, key, data):
        # Event resources use paginated lists and a wrapper when created.
        event = path.startswith("/events/")
        page = 1
        while True:
            suffix = f"?page={page}&per_page=100" if event else ""
            items = self.request("GET", path + suffix)[key]
            for item in items:
                if item["title"] == data["title"]:
                    identifier = item["id"]
                    body = dict(data, id=identifier) if event else data
                    self.request("PUT", f"{path}/{identifier}", body)
                    return identifier
            if not event or len(items) < 100:
                break
            page += 1
        created = self.request("POST", path, {"entity": data} if event else data)
        return created["extractor_id"] if key == "extractors" else created["id"]


def configure_inputs(api):
    # Pod stdout and notification receipts use UDP. The Docker startup burst
    # needs TCP backpressure when Fluent Bit drains the containers' buffers.
    udp_id = api.save("/system/inputs", "inputs", {
        "title": "Mini Checkers syslog",
        "type": "org.graylog2.inputs.syslog.udp.SyslogUDPInput", "global": True,
        "configuration": {
            "bind_address": "0.0.0.0", "port": 1514, "recv_buffer_size": 262144,
            "number_worker_threads": 1, "force_rdns": False, "allow_override_date": True,
            "store_full_message": False, "expand_structured_data": False,
        },
    })
    tcp_id = api.save("/system/inputs", "inputs", {
        "title": "Mini Checkers containers",
        "type": "org.graylog2.inputs.syslog.tcp.SyslogTCPInput", "global": True,
        "configuration": {
            "bind_address": "0.0.0.0", "port": 1514, "recv_buffer_size": 1048576,
            "number_worker_threads": 2, "force_rdns": False, "allow_override_date": True,
            "store_full_message": False, "expand_structured_data": False,
            "tls_enable": False, "use_null_delimiter": False, "max_message_size": 65536,
        },
    })
    extractors = f"/system/inputs/{tcp_id}/extractors"
    # Graylog can include the RFC 5424 application name and "-" before the Nginx JSON.
    api.save(extractors, "extractors", {
        "title": "Nginx access payload", "extractor_type": "regex", "source_field": "message",
        "target_field": "nginx_access_json",
        "extractor_config": {"regex_value": r'^\s*(?:[^\s{}]+ - )?\uFEFF?(\{"event":"http_access",.*\})\s*$'},
        "condition_type": "string", "condition_value": '"event":"http_access"',
        "order": 0, "cursor_strategy": "copy", "converters": [],
    })
    api.save(extractors, "extractors", {
        "title": "Nginx access JSON", "extractor_type": "json", "source_field": "nginx_access_json",
        "target_field": "http_access", "extractor_config": {"key_prefix": "http_"},
        "condition_type": "none", "condition_value": "",
        "order": 1, "cursor_strategy": "copy", "converters": [],
    })
    # Fluent Bit includes the pod directory in its pod_log field.
    api.save(f"/system/inputs/{udp_id}/extractors", "extractors", {
        "title": "Game API pod", "extractor_type": "regex", "source_field": "message",
        "target_field": "api_pod", "extractor_config": {"regex_value": r'default_(game-api-[0-9]+)_'},
        "condition_type": "string", "condition_value": "default_game-api-",
        "order": 2, "cursor_strategy": "copy", "converters": [],
    })
    return tcp_id


def allow_webhooks(api):
    path = "/system/urlallowlist"
    config = api.request("GET", path)
    existing = {entry["value"] for entry in config["entries"] if entry["type"] == "literal"}
    additions = []
    for level, *_ in RULES:
        url = f"http://notifications:8080/{level}"
        if url not in existing:
            additions.append({"id": str(uuid4()), "type": "literal", "value": url,
                              "title": f"Mini Checkers {level}"})
    if additions:
        config["entries"].extend(additions)
        api.request("PUT", path, config)


def configure_rules(api, input_id):
    for level, title, status, priority, description in RULES:
        notification = api.save("/events/notifications", "notifications", {
            "title": f"Mini Checkers {level} webhook", "description": description,
            "config": {"type": "http-notification-v1", "url": f"http://notifications:8080/{level}"},
        })
        api.save("/events/definitions", "event_definitions", {
            "title": title, "description": description, "priority": priority, "alert": True,
            "config": {
                "type": "aggregation-v1", "streams": [DEFAULT_STREAM], "group_by": [],
                "query": f"gl2_source_input:{input_id} AND http_event:http_access AND http_status:{status}",
                "search_within_ms": 60000, "execute_every_ms": 60000,
                "series": [{"type": "count", "id": "matches"}],
                "conditions": {"expression": {
                    "expr": ">", "left": {"expr": "number-ref", "ref": "matches"},
                    "right": {"expr": "number", "value": 0},
                }},
            },
            "key_spec": [], "notification_settings": {"grace_period_ms": 0, "backlog_size": 0},
            "notifications": [{"notification_id": notification}],
            "storage": [{"type": "persist-to-streams-v1", "streams": [EVENTS_STREAM]}],
        })


if __name__ == "__main__":
    try:
        graylog = Graylog()
        syslog_id = configure_inputs(graylog)
        allow_webhooks(graylog)
        configure_rules(graylog, syslog_id)
        print("Graylog configured: syslog/tcp and udp, upstream failure alert, WAF warning.")
    except (OSError, http.client.HTTPException, ValueError, RuntimeError) as error:
        sys.exit(str(error))
