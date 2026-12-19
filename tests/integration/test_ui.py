#!/usr/bin/env python3
"""Короткая проверка HTTPS и Firefox через публичный WAF. Нужны Firefox, geckodriver и certutil.
--http-only проверяет HTTP-ответы. --full запускает игровые сценарии через отдельный тестовый Nginx.
"""

import argparse
import base64
from contextlib import ExitStack, suppress
from functools import lru_cache
import io
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

from support import ROOT, client_tls, container_id, interruptible, player_access_key, run, seed_position, wait_for

HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@lru_cache(maxsize=1)
def frontend_http():
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=client_tls()))


def fetch(url, method="GET", data=None, *, authorize=False):
    payload = None if data is None else json.dumps(data).encode()
    request = urllib.request.Request(url, data=payload, method=method,
                                     headers={"Content-Type": "application/json"})
    if authorize:
        if request.type != "https":
            raise ValueError("Player credentials require an HTTPS frontend URL")
        request.add_unredirected_header("Authorization", "Bearer " + player_access_key())
    opener = frontend_http() if request.type == "https" else HTTP
    try:
        response = opener.open(request, timeout=20)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.status, response.headers, response.read()


class Bridge(socketserver.BaseRequestHandler):
    """Pass TLS bytes directly between the local client and the frontend container."""

    def handle(self):
        with subprocess.Popen(
            self.server.forward,
            stdin=self.request, stdout=self.request, stderr=subprocess.DEVNULL, cwd=ROOT,
        ) as process:
            try:
                process.wait(timeout=180)
            except subprocess.TimeoutExpired:
                process.kill()


def start_ui_origin(frontend):
    image = run("docker", "inspect", "--format", "{{.Image}}", frontend).stdout.strip()
    config = Path(__file__).with_name("ui-origin.conf").resolve()
    return run("docker", "run", "-d", "--rm", "--read-only", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges", "--network", "container:" + frontend,
               "--volumes-from", frontend + ":ro", "--tmpfs", "/tmp", "--tmpfs", "/var/lib/nginx:mode=1777",
               "-v", f"{config}:/etc/nginx/ui-origin.conf:ro", "--entrypoint", "nginx", image,
               "-c", "/etc/nginx/ui-origin.conf", "-g", "daemon off;").stdout.strip()


def stop_webdriver(driver):
    # Firefox and geckodriver share the test's private process group.
    with suppress(ProcessLookupError):
        os.killpg(driver.pid, signal.SIGTERM)
    try:
        driver.wait(timeout=10)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            os.killpg(driver.pid, signal.SIGKILL)
        driver.wait()


def firefox_profile():
    ca = Path(os.environ.get("CHECKERS_CA_FILE", ROOT / ".local/tls/ca.crt")).resolve()
    with tempfile.TemporaryDirectory() as directory:
        database = "sql:" + directory
        subprocess.run(["certutil", "-N", "-d", database, "--empty-password"], check=True)
        subprocess.run(["certutil", "-A", "-d", database, "-n", "Mini Checkers test CA",
                        "-t", "C,,", "-i", ca], check=True)
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as profile:
            for name in ("cert9.db", "key4.db"):
                profile.write(Path(directory) / name, name)
        return base64.b64encode(data.getvalue()).decode("ascii")


class Browser:
    def __init__(self, address):
        self.address = address
        self.session = self.call("POST", "/session", {"capabilities": {"alwaysMatch": {
            "browserName": "firefox", "acceptInsecureCerts": False, "moz:firefoxOptions": {
                "args": ["-headless"], "prefs": {"network.proxy.type": 0},
                "profile": firefox_profile(),
            },
        }}})["sessionId"]

    def call(self, method, path, data=None):
        status, _, body = fetch(self.address + path, method, data)
        value = json.loads(body)["value"]
        if status >= 400:
            raise AssertionError(value.get("message", "WebDriver command failed"))
        return value

    def command(self, method, path, data=None):
        return self.call(method, f"/session/{self.session}{path}", data)

    def js(self, script):
        return self.command("POST", "/execute/sync", {"script": script, "args": []})

    def wait(self, expression, seconds=40):
        wait_for(lambda: self.js("return " + expression), seconds, interval=0.15)

    def element(self, css):
        value = self.command("POST", "/element", {"using": "css selector", "value": css})
        return value["element-6066-11e4-a52e-4f735466cecf"]

    def click(self, css):
        self.wait(f"document.querySelector({json.dumps(css)})?.disabled !== true")
        self.command("POST", f"/element/{self.element(css)}/click", {})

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


def http_checks(url, full, http_only=False):
    status, headers, page = fetch(url + "/")
    assert status == 200 and b'id="board"' in page and b'/app.js' in page
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert "font-src 'self'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store"
    # Reserve three quota slots for login, create and close in the browser.
    if full or http_only:
        status, headers, body = fetch(url + "/api/hello")
        assert status == 200 and json.loads(body) == {"message": "hello-world"}
        assert headers["Cache-Control"] == "no-store"
    if not full:
        print("PASS HTTPS: frontend and security headers")
        return
    for path, mime in [("/app.js", "javascript"), ("/replay.js", "javascript"), ("/style.css", "text/css")]:
        status, headers, body = fetch(url + path)
        assert status == 200 and mime in headers["Content-Type"] and body
        assert "max-age=60" in headers.get_all("Cache-Control")
    assert json.loads(fetch(url + "/hello")[2]) == {"message": "hello-world"}
    assert fetch(url + "/missing")[0] == 404
    assert fetch(url + "/nginx.conf")[0] == 404
    assert fetch(url + "/api/games", "POST")[0] == 401
    status, _, created = fetch(url + "/api/games", "POST", authorize=True)
    assert status == 201
    game = json.loads(created)["game_id"]
    assert fetch(url + f"/api/games/{game}/moves", "POST",
                 {"from": [5, 0], "to": [4, 1]}, authorize=True)[0] == 401
    print("PASS HTTPS: static assets, security headers, proxy, 404, account and game authorization")


def trace_requests(browser):
    # Test-only fetch instrumentation: no app hooks, tokens or headers recorded.
    browser.js("""
      window.__originalFetch ??= window.fetch;
      const p = window.__pollProbe = {
        gets: 0, posts: 0, active: 0, max: 0, fail: false, reply: null,
        delay: 0, hiddenAt: null, hiddenGets: null, snapshots: 0
      };
      window.fetch = async (url, options) => {
        const method = options?.method || 'GET';
        p.active++; p.max = Math.max(p.max, p.active);
        try {
          if (method === 'GET') {
            p.gets++;
            if (p.limitStream && url.endsWith('/updates')) {
              p.limitStream = false;
              return new Response(null, {status: 429, headers: {'Retry-After': '2'}});
            }
            if (p.delay) await new Promise(resolve => setTimeout(resolve, p.delay));
            if (p.fail) throw new TypeError('Injected offline error');
            if (p.reply) {
              const reply = p.reply; p.reply = null;
              return new Response(JSON.stringify(reply), {status: 200});
            }
          } else {
            p.posts++;
            if (p.limitOnce) {
              p.limitOnce = false;
              return new Response(null, {status: 429, headers: {'Retry-After': '1'}});
            }
          }
          const response = await window.__originalFetch(url, options);
          if (!url.endsWith('/updates') || !response.ok) return response;
          const body = response.body.pipeThrough(new TransformStream({
            transform(chunk, output) {
              for (const byte of chunk) if (byte === 10) window.__pollProbe.snapshots++;
              output.enqueue(chunk);
            }
          }));
          return new Response(body, {headers: response.headers});
        } finally { p.active--; }
      };
      if (!window.__visibilityProbe) {
        document.addEventListener('visibilitychange', () => {
          const probe = window.__pollProbe;
          if (document.hidden) probe.hiddenAt = probe.gets;
          else if (probe.hiddenAt !== null) probe.hiddenGets = probe.gets - probe.hiddenAt;
        }, true);
        window.__visibilityProbe = true;
      }
    """)


def login_player(b):
    b.fill("#account-token", player_access_key())
    b.click("#login")
    b.wait("document.querySelector('#account-role').textContent === 'Игрок'")
    assert b.js("return !document.querySelector('#account-token').value")


def capture_checks(b, url, screenshot):
    white = b.new_tab(url)
    login_player(b)
    b.click("#create")
    b.wait("document.querySelector('#game-status').textContent === 'Ожидание игрока'")
    game = b.js("return document.querySelector('#game-id').value")
    black = b.new_tab(url)
    login_player(b)
    b.fill("#connect-id", game)
    b.click("#join")
    b.wait("document.querySelector('#player-side').textContent === 'Чёрные'")
    seed_position(game, [(2, 1, "w"), (5, 0, "w"), (1, 2, "b"), (3, 6, "b")])
    b.switch(white)
    b.wait("document.querySelector('#game-version').textContent === '3'")
    assert b.js("return document.querySelector('[data-row=\"5\"][data-col=\"0\"]').disabled")
    b.click('[data-row="2"][data-col="1"]')
    b.click('[data-row="0"][data-col="3"]')
    b.wait("document.querySelector('#turn-badge').textContent === 'Продолжите бой'")
    assert b.js("return document.querySelectorAll('.piece.king').length === 1 && document.querySelectorAll('.cell.captured').length === 1")
    assert b.js("return !!document.querySelector('.piece.king svg')")
    b.command("POST", "/refresh", {})
    b.wait("document.querySelector('#turn-badge').textContent === 'Продолжите бой'")
    assert b.js("return document.querySelector('.selected').dataset.row === '0' && document.querySelector('.selected').dataset.col === '3'")
    assert b.js("return document.querySelector('[data-row=\"5\"][data-col=\"0\"]').disabled")
    screenshot.write_bytes(base64.b64decode(b.command("GET", "/screenshot")))
    b.click('[data-row="4"][data-col="7"]')
    b.wait("document.querySelector('#game-status').textContent === 'Партия завершена'")
    assert b.js("return document.querySelector('#turn-status').textContent === 'Победили белые' && document.querySelectorAll('.cell.captured').length === 0")
    assert b.js("return document.querySelector('#black-count').textContent === '0' && document.querySelector('#white-count').textContent === '2'")
    b.switch(black)
    b.wait("document.querySelector('#game-status').textContent === 'Партия завершена'")
    print("PASS captures UI: compulsory capture, promotion during chain, forced selection after reload, ghost removal, automatic win")

    b.switch(white)
    b.click("#switch-game")
    b.click("#create")
    b.wait("document.querySelector('#game-status').textContent === 'Ожидание игрока'")
    game = b.js("return document.querySelector('#game-id').value")
    b.switch(black)
    b.click("#switch-game")
    b.fill("#connect-id", game)
    b.click("#join")
    b.wait("document.querySelector('#game-id').value === " + json.dumps(game))
    seed_position(game, [(6, 1, "b"), (4, 7, "w")], "black")
    b.click("#refresh")
    b.wait("document.querySelector('#game-version').textContent === '3'")
    b.click('[data-row="6"][data-col="1"]')
    b.click('[data-row="7"][data-col="0"]')
    b.wait("document.querySelector('[data-row=\"7\"][data-col=\"0\"] .piece.black.king') !== null")
    b.switch(white)
    b.wait("document.querySelector('#game-version').textContent === '4'")
    b.click('[data-row="4"][data-col="7"]')
    b.click('[data-row="3"][data-col="6"]')
    b.wait("document.querySelector('#game-version').textContent === '5'")
    b.switch(black)
    b.wait("document.querySelector('#game-version').textContent === '5'")
    b.click('[data-row="7"][data-col="0"]')
    b.click('[data-row="4"][data-col="3"]')
    b.wait("document.querySelector('[data-row=\"4\"][data-col=\"3\"] .piece.black.king') !== null")
    print("PASS captures UI: black promotion and distant king move through the real API")


def browser_smoke(b, url):
    b.new_tab(url)
    assert b.js("return document.querySelector('#join').hidden && !document.querySelector('#login-form').hidden")
    if os.environ.get("CHECKERS_ACCESS_TOKEN"):
        login_player(b)
        b.click("#create")
        b.wait("document.querySelector('#game-status').textContent === 'Ожидание игрока'")
        assert b.js("return document.querySelectorAll('.piece').length") == 24
        b.click("#finish")
        b.command("POST", "/alert/accept", {})
        b.wait("document.querySelector('#game-status').textContent === 'Партия завершена'")
    print("PASS Firefox: game board and player controls")


def chat_checks(b, white, black):
    # A rejected POST keeps the draft. The open stream stays connected.
    b.switch(black)
    b.wait("!document.querySelector('#chat-send').disabled")
    trace_requests(b)
    b.fill("#chat-text", "Привет, <b>белые</b>!")
    b.js("window.__pollProbe.limitOnce = true")
    b.click("#chat-send")
    b.wait("document.querySelector('#message').textContent.includes('Слишком много запросов')")
    assert b.js("return document.body.innerText.split('Слишком много запросов').length === 2")
    assert b.js("return document.querySelector('#chat-text').value === 'Привет, <b>белые</b>!'")
    b.wait("!document.querySelector('#message').textContent")
    assert b.js("return window.__pollProbe.posts === 1 && !document.querySelector('#chat-log p')")
    b.click("#chat-send")
    b.wait("document.querySelector('#chat-log p') && !document.querySelector('#chat-text').value")
    assert b.js("return window.__pollProbe.posts === 2 && window.__pollProbe.gets === 0")

    b.switch(white)
    b.wait("document.querySelector('#chat-log span')?.textContent === 'Привет, <b>белые</b>!'")
    assert b.js("""
        return !document.querySelector('#chat-log span b')
            && document.querySelector('#chat-log b').textContent === document.querySelector('#black-name').textContent
            && document.querySelector('#game-version').textContent === '2'
            && document.querySelector('.selected') === window.__selectedCell
            && window.__pollProbe.gets === 1;
    """)
    print("PASS chat: 429 displayed once, draft kept, stream delivers plain text without clearing selection")


def browser_checks(browser, url, screenshot):
    b = browser
    white = b.new_tab(url)
    b.wait("document.fonts.size > 0 && [...document.fonts].every(f => f.status === 'loaded')")
    b.wait("!document.querySelector('#reload-leaders').disabled")
    status, _, payload = fetch(url + "/api/leaderboard")
    assert status == 200
    leaders = json.loads(payload)
    assert b.js("return Array.from(document.querySelectorAll('#leader-rows tr'), row => row.cells[1].textContent)") == [
        entry["username"] for entry in leaders
    ]
    assert b.js("return document.querySelector('#leaderboard').hidden") == (not leaders)
    if not leaders:
        assert b.js("return document.querySelector('#leader-note').textContent.includes('Пока нет')")
    b.click("#show-leaders")
    b.wait("document.querySelector('#leaders-dialog[open] #leaderboard')")
    b.click("#close-leaders")
    b.wait("!document.querySelector('#leaders-dialog').open")
    standings = "#leaderboard" if leaders else "#leader-note"
    assert b.js(f"return document.querySelector('{standings}').getClientRects().length")
    assert b.js("return document.querySelectorAll('.cell:not(:disabled)').length === 0")
    assert b.js("""
        const board = document.querySelector('#board').getBoundingClientRect();
        return document.querySelector('aside').getBoundingClientRect().right <= board.left
            && document.querySelector('.controls').getBoundingClientRect().left >= board.right
            && board.bottom <= innerHeight && Math.abs(board.width - board.height) < 1;
    """)
    position = "return Array.from(document.querySelectorAll('.cell'), c => c.getAttribute('aria-label'))"
    preview = b.js(position)
    assert preview[0].startswith("a8:") and preview[-1].startswith("h1:")
    color = "return getComputedStyle(document.querySelector('.cell.dark')).backgroundColor"
    b.click("#show-settings")
    b.wait("document.querySelector('#settings').open")
    assert b.js("return document.querySelector('input[name=theme]:checked').value") == "blue"
    blue = b.js(color)
    b.click("input[name=theme][value=green]")
    green = b.js(color)
    assert green != blue and b.js(position) == preview
    b.click("input[name=theme][value=brown]")
    assert b.js(color) not in (blue, green)
    b.click("input[name=theme][value=blue]")
    assert b.js(color) == blue and b.js(position) == preview
    b.click("#settings button")
    b.wait("!document.querySelector('#settings').open")
    b.click("#switch-game")
    assert b.js("return document.activeElement.id === 'account-token'")
    b.click("#show-rules")
    b.wait("document.querySelector('#rules').open")
    b.click("#rules button")
    b.wait("!document.querySelector('#rules').open")
    login_player(b)
    b.fill("#connect-id", "not-a-game")
    b.click("#join")
    b.wait("document.querySelector('#message').classList.contains('error')")
    b.click("#create")
    b.wait("document.querySelector('#game-status').textContent === 'Ожидание игрока'")
    game = b.js("return document.querySelector('#game-id').value")
    assert b.js("return document.querySelectorAll('.piece').length") == 24
    assert b.js(position) == preview
    assert b.js("return document.querySelectorAll('.cell:not(:disabled)').length") == 0
    assert b.js("return document.querySelector('#player-side').textContent") == "Белые"
    assert b.js("return !document.body.textContent.includes(JSON.parse(sessionStorage.getItem('mini-checkers:player:' + document.querySelector('#game-id').value)).player_token) && !location.href.includes('token') && localStorage.length === 0")
    b.js("navigator.clipboard.writeText = async text => { window.__copied = text; }")
    b.click("#copy-id")
    b.wait("window.__copied === document.querySelector('#game-id').value")
    b.click("#copy-link")
    b.wait("window.__copied === location.origin + '/#' + document.querySelector('#game-id').value")
    print("PASS UI: invalid ID, create, initial board, waiting state, credentials private")

    # Use the UI's noopener link: the new tab must not inherit white's key.
    handles = b.command("GET", "/window/handles")
    b.click('a[target="_blank"]')
    added = wait_for(lambda: set(b.command("GET", "/window/handles")) - set(handles), seconds=10)
    black = added.pop()
    b.switch(black)
    b.wait("document.querySelectorAll('.cell').length === 64")
    assert b.js("return sessionStorage.length") == 0
    login_player(b)
    b.fill("#connect-id", game)
    b.click("#join")
    b.wait("document.querySelector('#player-side').textContent === 'Чёрные'")
    print("PASS UI: second tab has no inherited key and joins as black")

    b.switch(white)
    b.wait("document.querySelector('#turn-badge').textContent === 'Ваш ход'")
    assert b.js("return document.querySelector('.to-move').id === 'white-side'")
    trace_requests(b)
    b.click('[data-row="5"][data-col="0"]')
    assert b.js("return document.querySelectorAll('.cell.legal').length") == 1
    b.js("window.__selectedCell = document.querySelector('.selected')")
    chat_checks(b, white, black)
    trace_requests(b)
    b.click("#switch-game")
    b.fill("#connect-id", "draft")
    b.wait("window.__pollProbe.snapshots >= 2", seconds=8)
    assert b.js("return window.__pollProbe.gets === 0")
    assert b.js("return document.querySelector('.selected') === window.__selectedCell && document.querySelector('#connect-id').value === 'draft'")
    b.fill("#connect-id", game)
    b.click("#switch-game")
    print("PASS stream: two updates without a new GET preserve selection, DOM and input")

    # A manual refresh neither opens another stream nor allows a second refresh.
    b.js("window.__pollProbe.delay = 400")
    b.click("#refresh")
    b.wait("window.__pollProbe.active === 1 && document.querySelector('#refresh').disabled", seconds=2)
    b.js("document.querySelector('#refresh').click()")
    b.wait("!document.querySelector('#refresh').disabled && window.__pollProbe.active === 0")
    assert b.js("return window.__pollProbe.max === 1 && window.__pollProbe.gets === 1")
    b.js("window.__pollProbe.delay = 0")
    older_state = json.loads(fetch(url + f"/api/games/{game}")[2])
    # Replay an older chat page for the same version of the board.
    b.js("window.__pollProbe.reply = " + json.dumps(older_state | {"messages": []}))
    b.click("#refresh")
    b.wait("window.__pollProbe.reply === null && !document.querySelector('#refresh').disabled")
    assert b.js("return document.querySelector('#chat-log span')?.textContent") == "Привет, <b>белые</b>!"
    for side, name in older_state["players"].items():
        assert name and b.js(f"return document.querySelector('#{side}-name').textContent") == name
    screenshot.write_bytes(base64.b64decode(b.command("GET", "/screenshot")))
    b.click('[data-row="4"][data-col="1"]')
    b.wait("document.querySelector('#game-version').textContent === '3'")
    assert b.js("return document.querySelectorAll('.cell:not(:disabled)').length") == 0
    b.js("window.__pollProbe.reply = " + json.dumps(older_state))
    b.click("#refresh")
    b.wait("window.__pollProbe.reply === null && window.__pollProbe.active === 0")
    assert b.js("return document.querySelector('#game-version').textContent") == "3"
    assert b.js("return window.__pollProbe.max === 1 && window.__pollProbe.posts === 1")
    print("PASS stream: user requests serialized, POST not retried, older cached version ignored")

    b.switch(black)
    b.wait("document.querySelector('#turn-badge').textContent === 'Ваш ход'")
    b.click('[data-row="2"][data-col="1"]')
    b.click('[data-row="3"][data-col="0"]')
    b.wait("document.querySelector('#game-version').textContent === '4'")
    time.sleep(3)
    b.switch(white)
    b.wait("document.querySelector('#game-version').textContent === '4'")
    assert b.js("return window.__pollProbe.hiddenGets") == 0
    b.command("POST", "/refresh", {})
    b.wait("document.querySelector('#game-id').value !== '' && !document.querySelector('#refresh').disabled")
    assert b.js("return document.querySelector('#player-side').textContent") == "Белые"
    assert b.js("return document.querySelector('#account-role').textContent === 'Игрок' && !document.querySelector('#account-token').value")
    b.wait("document.querySelector('#turn-badge').textContent === 'Ваш ход'")
    print("PASS stream: join and moves arrive automatically, hidden tab pauses, return refreshes; reload preserves white")

    live = b.js(position)
    b.click("#replay-first")
    assert b.js(position) == preview
    assert b.js("return document.querySelector('#match').hidden && document.querySelector('#return-live').getClientRects().length")
    assert b.js("return document.querySelector('#finish').disabled && !document.querySelector('.cell:enabled')")
    b.click("#return-live")
    assert b.js(position) == live
    assert b.js("return document.querySelector('#finish:enabled')?.getClientRects().length && !!document.querySelector('.cell:enabled')")
    print("PASS replay: a player cannot move or resign while viewing an earlier position")

    assert b.js("return location.hash") == "#" + game
    b.click(".brand")
    b.wait("!location.hash && document.querySelector('#create')?.getClientRects().length && !document.querySelector('#create').disabled")
    assert b.js(position) == preview
    assert b.js("return document.querySelector('#invite').hidden && document.querySelector('#chat').hidden")
    b.fill("#connect-id", game)
    b.click("#open")
    b.wait("document.querySelector('#player-side').textContent === 'Белые' && document.querySelector('#game-version').textContent === '4'")
    print("PASS navigation: brand opens the lobby, reopening the ID restores the same account and side")

    b.new_tab(url)
    assert b.js("return document.querySelector('#account-token').value === ''")
    b.fill("#connect-id", url + "/#" + game)
    b.click("#open")
    b.wait("document.querySelector('#player-side').textContent === 'Зритель'")
    assert b.js("return document.querySelector('#finish').disabled && document.querySelectorAll('.cell:not(:disabled)').length === 0")
    assert b.js("return document.querySelector('#chat-form').hidden && document.querySelector('#chat-log p') !== null")
    b.click("#switch-game")
    assert b.js("return document.querySelector('#join').hidden && document.querySelector('#new-game').hidden")
    assert b.js("return document.querySelector('#player-side').textContent") == "Зритель"
    login_player(b)
    b.click("#join")
    b.wait("document.querySelector('#message').textContent.includes('нельзя занять место')")
    assert b.js("return document.querySelector('#player-side').textContent") == "Зритель"
    print("PASS UI: spectator opens the shared link without a key; third join fails without changing role")

    b.switch(black)
    b.click("#finish")
    b.command("POST", "/alert/accept", {})
    b.wait("document.querySelector('#game-status').textContent === 'Партия завершена'")
    assert b.js("return document.querySelector('#turn-status').textContent") == "Победили белые"
    b.switch(white)
    b.wait("document.querySelector('#game-status').textContent === 'Партия завершена'")
    assert b.js("return document.querySelectorAll('.cell:not(:disabled)').length === 0")
    assert b.js("return document.querySelector('#chat-form').hidden && document.querySelectorAll('#chat-log p').length === 1")
    trace_requests(b)
    time.sleep(3.5)
    assert b.js("return window.__pollProbe.gets === 0 && window.__pollProbe.snapshots === 0")
    print("PASS stream: resignation arrives automatically and finished game stops updates")

    b.click("#switch-game")
    b.click("#create")
    b.wait("document.querySelector('#game-status').textContent === 'Ожидание игрока'")
    assert b.js("return !document.querySelector('#chat-form').hidden && !document.querySelector('#chat-log p')")
    trace_requests(b)
    b.js("window.__pollProbe.limitStream = window.__pollProbe.fail = true")
    b.wait("document.querySelector('#message').textContent.includes('через 2 с')", seconds=7)
    assert b.js("return document.body.innerText.split('Слишком много запросов').length === 2")
    b.wait("document.querySelector('#message').textContent.includes('через 1 с')", seconds=2)
    assert b.js("return window.__pollProbe.gets === 1")
    b.wait("document.querySelector('#sync-status').textContent.includes('Повтор через 3 с')", seconds=3)
    count = b.js("return window.__pollProbe.gets")
    time.sleep(1.5)
    assert b.js("return window.__pollProbe.gets") == count
    assert b.js("return document.querySelector('#finish').disabled")
    b.js("window.__pollProbe.fail = false")
    b.wait("!document.querySelector('#finish').disabled && document.querySelector('#sync-status').textContent.includes('каждые 3 с')", seconds=5)
    assert b.js("return window.__pollProbe.posts") == 0
    assert b.js("return window.__pollProbe.gets === 3 && !document.querySelector('#message').textContent")
    print("PASS stream: one 429 countdown, Retry-After, offline backoff and recovery with GET only")
    b.click("#finish")
    b.command("POST", "/alert/accept", {})
    b.wait("document.querySelector('#turn-status').textContent === 'Игра закрыта'")
    b.command("POST", "/window/rect", {"width": 390, "height": 844})
    assert b.js("return document.documentElement.scrollWidth <= window.innerWidth")
    print("PASS UI: close waiting game, narrow viewport has no horizontal overflow")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--docker-bridge", action="store_true", help="проверить WAF через TCP-туннель Docker")
    mode.add_argument("--full", action="store_true", help="проверить игру на отдельном тестовом входе")
    parser.add_argument("--http-only", action="store_true")
    run_browser(**vars(parser.parse_args()))


def run_browser(scenario=None, *, full=True, docker_bridge=False, http_only=False):
    os.chdir(ROOT)
    with interruptible(), ExitStack() as cleanup:
        url = os.environ.get("FRONTEND_URL", "https://127.0.0.1:8000").rstrip("/")
        if docker_bridge or full:
            frontend = container_id("frontend")
            target = frontend
            if full:
                if not scenario:
                    player_access_key()
                target = start_ui_origin(frontend)
                cleanup.callback(run, "docker", "stop", "-t", "1", target)
            server = cleanup.enter_context(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Bridge))
            server.daemon_threads = True
            server.forward = ["docker", "exec", "-i", target, "nc", "-w", "15", "127.0.0.1",
                              "18443" if full else "8080"]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cleanup.callback(server.shutdown)
            url = f"https://127.0.0.1:{server.server_address[1]}"
            print("INFO TLS bridge to " + ("private UI test origin" if full else "public WAF"))
        if not url.startswith("https://"):
            raise SystemExit("FRONTEND_URL must use https://")
        http_checks(url, full and not scenario, http_only)
        if http_only:
            return
        if not shutil.which("geckodriver") or not shutil.which("certutil"):
            raise SystemExit("Browser checks need Firefox, geckodriver and NSS certutil (or use --http-only)")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        address = f"http://127.0.0.1:{port}"
        with tempfile.TemporaryFile() as log:
            driver = subprocess.Popen(["geckodriver", "--host", "127.0.0.1", "--port", str(port)],
                                      stdout=log, stderr=log, start_new_session=True)
            cleanup.callback(stop_webdriver, driver)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    if fetch(address + "/status")[0] == 200:
                        break
                except OSError:
                    time.sleep(0.2)
            browser = Browser(address)
            cleanup.callback(browser.command, "DELETE", "", None)
            desktop = {"width": 1440, "height": 986}
            browser.command("POST", "/window/rect", desktop)
            if not full:
                browser_smoke(browser, url)
                return
            screenshot = Path(os.environ.get("UI_SCREENSHOT", str(ROOT / "build/test-artifacts/t01-ui.png")))
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            if scenario:
                scenario(browser, url, screenshot.parent / "roles")
                return
            browser_checks(browser, url, screenshot)
            browser.command("POST", "/window/rect", desktop)
            capture_checks(browser, url, screenshot.parent / "t01-capture.png")
            print(f"PASS browser scenarios; screenshot: {screenshot}")


if __name__ == "__main__":
    main()
