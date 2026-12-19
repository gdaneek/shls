#!/usr/bin/env python3
"""Проверки HTTPS и Firefox. Для игры в двух вкладках используйте --full."""

import argparse
import base64
from contextlib import ExitStack, suppress
import io
import json
import os
from pathlib import Path
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile

from support import ROOT, client_tls, container_id, interruptible, player_access_key, run, wait_for


class Bridge(socketserver.BaseRequestHandler):
    """Передаёт TLS без расшифровки в контейнер frontend."""

    def handle(self):
        with subprocess.Popen(self.server.forward, stdin=self.request, stdout=self.request,
                              stderr=subprocess.DEVNULL, cwd=ROOT) as process:
            try:
                process.wait(timeout=180)
            except subprocess.TimeoutExpired:
                process.kill()


def bridge_url(cleanup, full):
    target = container_id("frontend")
    if full:
        # У полного сценария отдельный вход, чтобы он не исчерпал квоту публичного WAF.
        image = run("docker", "inspect", "--format", "{{.Image}}", target).stdout.strip()
        config = Path(__file__).with_name("ui-origin.conf").resolve()
        target = run("docker", "run", "-d", "--rm", "--read-only", "--cap-drop", "ALL",
                     "--security-opt", "no-new-privileges", "--network", "container:" + target,
                     "--volumes-from", target + ":ro", "--tmpfs", "/tmp", "--tmpfs", "/var/lib/nginx:mode=1777",
                     "-v", f"{config}:/etc/nginx/ui-origin.conf:ro", "--entrypoint", "nginx", image,
                     "-c", "/etc/nginx/ui-origin.conf", "-g", "daemon off;").stdout.strip()
        cleanup.callback(run, "docker", "stop", "-t", "1", target)
    server = cleanup.enter_context(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Bridge))
    server.daemon_threads = True
    server.forward = ["docker", "exec", "-i", target, "nc", "-w", "15", "127.0.0.1", "18443" if full else "8080"]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cleanup.callback(server.shutdown)
    return f"https://127.0.0.1:{server.server_address[1]}"


def http_checks(url, http_only):
    if not url.startswith("https://"):
        raise SystemExit("FRONTEND_URL must use https://")
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPSHandler(context=client_tls()))
    with client.open(url + "/", timeout=20) as response:
        page = response.read()
        assert response.status == 200 and b'id="board"' in page and b'/app.js' in page
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        assert response.headers["Cache-Control"] == "no-store"
    if http_only:
        with client.open(url + "/api/hello", timeout=20) as response:
            assert json.load(response) == {"message": "hello-world"}
    print("PASS HTTPS and security headers")


def firefox_profile():
    ca = Path(os.environ.get("CHECKERS_CA_FILE", ROOT / ".local/tls/ca.crt")).resolve()
    with tempfile.TemporaryDirectory() as directory:
        database = "sql:" + directory
        run("certutil", "-N", "-d", database, "--empty-password")
        run("certutil", "-A", "-d", database, "-n", "Mini Checkers test CA", "-t", "C,,", "-i", ca)
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as profile:
            for name in ("cert9.db", "key4.db"):
                profile.write(Path(directory) / name, name)
        return base64.b64encode(data.getvalue()).decode("ascii")


def stop_webdriver(driver):
    # Firefox и geckodriver запускаются в одной группе процессов.
    with suppress(ProcessLookupError):
        os.killpg(driver.pid, signal.SIGTERM)
    try:
        driver.wait(timeout=10)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            os.killpg(driver.pid, signal.SIGKILL)
        driver.wait()


class Browser:
    def __init__(self, cleanup):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        driver = subprocess.Popen(["geckodriver", "--host", "127.0.0.1", "--port", str(port)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        cleanup.callback(stop_webdriver, driver)
        self.url = f"http://127.0.0.1:{port}"
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        wait_for(self.ready, seconds=20, interval=0.2)
        options = {"args": ["-headless"], "prefs": {"network.proxy.type": 0}, "profile": firefox_profile()}
        session = self.command("POST", "/session", {"capabilities": {"alwaysMatch": {
            "browserName": "firefox", "acceptInsecureCerts": False, "moz:firefoxOptions": options,
        }}})
        self.url += "/session/" + session["sessionId"]
        cleanup.callback(self.close)
        self.command("POST", "/window/rect", {"width": 1440, "height": 986})

    def close(self):
        # Если Firefox завис при выходе, stop_webdriver завершит всю группу.
        with suppress(TimeoutError):
            self.command("DELETE", "")

    def ready(self):
        try:
            return self.command("GET", "/status")["ready"]
        except OSError:
            return False

    def command(self, method, path, data=None):
        body = json.dumps(data).encode() if data is not None else None
        command = urllib.request.Request(self.url + path, data=body, method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            with self.http.open(command, timeout=20) as response:
                return json.load(response)["value"]
        except urllib.error.HTTPError as error:
            raise AssertionError(json.load(error)["value"]["message"]) from None

    def js(self, script):
        return self.command("POST", "/execute/sync", {"script": script, "args": []})

    def wait(self, expression):
        wait_for(lambda: self.js("return " + expression), seconds=40, interval=0.15)

    def wait_text(self, css, text):
        self.wait(f"document.querySelector({json.dumps(css)})?.textContent === {json.dumps(text)}")

    def element(self, css):
        value = self.command("POST", "/element", {"using": "css selector", "value": css})
        return value["element-6066-11e4-a52e-4f735466cecf"]

    def click(self, css, *, confirm=False):
        self.wait(f"document.querySelector({json.dumps(css)})?.matches(':not(:disabled)')")
        self.command("POST", f"/element/{self.element(css)}/click", {})
        if confirm:
            self.command("POST", "/alert/accept", {})

    def fill(self, css, text):
        element = self.element(css)
        self.command("POST", f"/element/{element}/clear", {})
        self.command("POST", f"/element/{element}/value", {"text": text})

    def new_tab(self, url):
        handle = self.command("POST", "/window/new", {"type": "tab"})["handle"]
        self.switch(handle)
        self.command("POST", "/url", {"url": url})
        self.wait("document.querySelectorAll('.cell').length === 64")
        return handle

    def switch(self, handle):
        self.command("POST", "/window", {"handle": handle})

    def login(self, key, role):
        self.fill("#account-token", key)
        self.click("#login")
        self.wait_text("#account-role", role)
        assert self.js("return !document.querySelector('#account-token').value")


def browser_smoke(b, url):
    b.new_tab(url)
    assert b.js("return document.querySelector('#join').hidden && !document.querySelector('#login-form').hidden")
    if os.environ.get("CHECKERS_ACCESS_TOKEN"):
        b.login(player_access_key(), "Игрок")
        b.click("#create")
        b.wait_text("#game-status", "Ожидание игрока")
        b.click("#finish", confirm=True)
        b.wait_text("#game-status", "Партия завершена")
    print("PASS Firefox: game board and player controls")


def browser_checks(b, url):
    white = b.new_tab(url)
    b.login(player_access_key(), "Игрок")
    b.click("#create")
    b.wait_text("#game-status", "Ожидание игрока")
    game = b.js("return document.querySelector('#game-id').value")
    assert b.js("""return !/[a-f0-9]{64}/i.test(document.body.innerText + location.href)
                   && !localStorage.length && !document.querySelector('.cell:enabled')""")
    b.js("navigator.clipboard.writeText = async text => { window.__copied = text; }")
    b.click("#copy-link")
    assert b.js("return window.__copied") == url + "/#" + game

    # Ссылка открывает новую вкладку без ключа белых.
    handles = b.command("GET", "/window/handles")
    b.click('a[target="_blank"]')
    black, = wait_for(lambda: set(b.command("GET", "/window/handles")) - set(handles))
    b.switch(black)
    b.wait("document.querySelectorAll('.cell').length === 64")
    assert b.js("return !window.opener && !sessionStorage.length")
    b.login(player_access_key(), "Игрок")
    b.fill("#connect-id", game)
    b.click("#join")
    b.wait_text("#player-side", "Чёрные")
    b.switch(white)
    b.wait_text("#turn-badge", "Ваш ход")
    b.click('[data-row="5"][data-col="0"]')

    b.switch(black)
    b.fill("#chat-text", "Привет, <b>белые</b>!")
    b.click("#chat-send")
    b.wait("document.querySelector('#chat-log p') && !document.querySelector('#chat-text').value")
    b.switch(white)
    b.wait_text("#chat-log span", "Привет, <b>белые</b>!")
    assert b.js("return !document.querySelector('#chat-log span b') && !!document.querySelector('.selected')")
    b.click('[data-row="4"][data-col="1"]')
    b.wait_text("#game-version", "3")
    assert b.js("return !document.querySelector('.cell:enabled')")

    b.switch(black)
    b.wait_text("#turn-badge", "Ваш ход")
    b.click('[data-row="2"][data-col="1"]')
    b.click('[data-row="3"][data-col="0"]')
    b.wait_text("#game-version", "4")
    b.switch(white)
    b.wait_text("#game-version", "4")
    b.command("POST", "/refresh", {})
    b.wait_text("#player-side", "Белые")
    b.wait_text("#turn-badge", "Ваш ход")
    b.click("#replay-first")
    assert b.js("return document.querySelector('#finish').disabled && !document.querySelector('.cell:enabled')")
    b.click("#return-live")
    assert b.js("return !document.querySelector('#finish').disabled && !!document.querySelector('.cell:enabled')")

    b.switch(black)
    b.click("#finish", confirm=True)
    b.wait_text("#game-status", "Партия завершена")
    b.switch(white)
    b.wait_text("#turn-status", "Победили белые")
    print("PASS Firefox: separate player sessions, chat, live moves, reload, replay and resignation")


def run_browser(scenario=None, *, full=True, docker_bridge=False, http_only=False):
    with interruptible(), ExitStack() as cleanup:
        url = (bridge_url(cleanup, full) if docker_bridge or full else
               os.environ.get("FRONTEND_URL", "https://127.0.0.1:8000").rstrip("/"))
        http_checks(url, http_only)
        if not http_only:
            check = scenario or (browser_checks if full else browser_smoke)
            check(Browser(cleanup), url)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--docker-bridge", action="store_true", help="проверить WAF через TCP-туннель Docker")
    mode.add_argument("--full", action="store_true", help="проверить игру на отдельном тестовом входе")
    parser.add_argument("--http-only", action="store_true", help="проверить HTTPS без Firefox")
    run_browser(**vars(parser.parse_args()))
