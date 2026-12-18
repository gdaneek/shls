"""Проверяет выдачу ключа, смену роли, блокировку и её снятие в Firefox."""

import base64
from contextlib import ExitStack
import os
import secrets

from support import redis, request, sql, wait_for


def login(b, name, key):
    b.fill("#account-token", key)
    b.click("#login")
    b.wait(f"document.querySelector('#account-name').textContent.includes('{name}')"
           " && document.querySelector('#logout').getClientRects().length")


def unavailable(b, controls):
    assert b.js(f"""return [...document.querySelectorAll('{controls}')]
        .every(el => el.disabled || !el.getClientRects().length)""")


def select(b, selector, value):
    b.click(f'{selector} option[value="{value}"]')


def confirm(b, selector):
    b.click(selector)
    b.command("POST", "/alert/accept", {})


def register(b, name, role=None):
    b.fill("#username", name)
    if role:
        select(b, "#user-role", role)
    if role and role != "player":
        confirm(b, "#save-user")
    else:
        b.click("#save-user")
    b.wait("document.querySelector('#issued-key').open")
    assert b.js("return document.querySelector('#new-key').readOnly")
    key = b.js("return document.querySelector('#new-key').value")
    b.click("#close-key")
    b.wait("!document.querySelector('#issued-key').open && !document.querySelector('#new-key').value")
    return key


def snapshot(b, path):
    b.wait("document.fonts.status === 'loaded' && !document.querySelector('#reload-leaders').disabled")
    assert b.js("""
        const key = /[a-f0-9]{64}/i;
        return !document.querySelector('#issued-key').open && !key.test(document.body.innerText)
            && [...document.querySelectorAll('input, textarea')].every(el =>
                !el.getClientRects().length || !key.test(el.value));
    """)
    path.write_bytes(base64.b64decode(b.command("GET", "/screenshot")))


def role_checks(b, url, screenshot):
    screenshot.mkdir(parents=True, exist_ok=True)
    suffix = secrets.token_hex(3)
    admin, clerk, judge, white, black = [name + suffix for name in ("admin_", "reg_", "ref_", "mira_", "ivan_")]
    users = ", ".join(f"'{name}'" for name in (admin, clerk, judge, white, black))
    with ExitStack() as cleanup:
        # Use only temporary accounts, including the administrator shown on screen.
        if sql(f"SELECT count(*) FROM app_users WHERE username IN ({users})") != "0":
            raise RuntimeError("A test username is already in use")
        cleanup.callback(sql, f"DELETE FROM app_users WHERE username IN ({users})")
        cleanup.callback(sql, f"DELETE FROM user_bans WHERE username IN ({users})")
        code, _, issued = request("POST", "/users", access=os.environ["CHECKERS_ADMIN_TOKEN"],
                                  body={"username": admin, "role": "admin"})
        assert code == 201
        admin_tab = b.new_tab(url)
        b.fill("#account-token", "0" * 64)
        b.click("#login")
        b.wait("document.querySelector('#message').classList.contains('error')")
        assert b.js("return !sessionStorage.getItem('mini-checkers:account')")
        login(b, admin, issued["access_token"])
        unavailable(b, "#create, #join")
        snapshot(b, screenshot / "admin.png")
        clerk_key = register(b, clerk, "registrar")
        judge_key = register(b, judge, "player")
        b.click("#change-role")
        b.fill("#username", judge)
        select(b, "#user-role", "moderator")
        confirm(b, "#save-user")
        wait_for(lambda: request("GET", "/me", access=judge_key)[2].get("role") == "moderator")

        b.new_tab(url)
        login(b, clerk, clerk_key)
        unavailable(b, "#user-role, #change-role, #show-bans, #create, #join")
        snapshot(b, screenshot / "registrar.png")
        white_key = register(b, white)
        black_key = register(b, black)
        b.click("#logout")
        b.wait("document.querySelector('#login').getClientRects().length"
               " && !document.querySelector('#account-token').value")
        unavailable(b, "#save-user, #logout")
        assert b.js("return !sessionStorage.getItem('mini-checkers:account')")

        code, _, game = request("POST", "/games", access=white_key)
        assert code == 201
        game_id = game["game_id"]
        cleanup.callback(redis, "DEL", f"game:{game_id}")
        cleanup.callback(sql, f"DELETE FROM games WHERE id = '{game_id}'")
        login(b, black, black_key)
        unavailable(b, "#save-user, #show-bans")
        b.fill("#connect-id", game_id)
        b.click("#join")
        b.wait("document.querySelector('#player-side').textContent === 'Чёрные'")
        unavailable(b, "#moderate")

        b.new_tab(url)
        login(b, judge, judge_key)
        unavailable(b, "#save-user, #show-bans, #create, #join")
        b.fill("#connect-id", game_id)
        b.click("#open")
        b.wait("document.querySelector('#moderate').getClientRects().length")
        b.click("#moderate")
        select(b, "#ban-side", "black")
        b.fill("#ban-reason", "Подсказки во время партии")
        snapshot(b, screenshot / "moderator.png")
        confirm(b, "#confirm-ban")
        b.wait("document.querySelector('#chat-log').textContent.includes('Подсказки во время партии')")
        assert request("GET", "/me", access=black_key)[2]["banned"]
        case, = request("GET", f"/bans?username={black}", access=issued["access_token"])[2]
        assert case["status"] == "pending" and case["issued_by"] == judge

        b.new_tab(url)
        login(b, black, black_key)
        unavailable(b, "#create, #join, #save-user, #show-bans")
        assert b.js("return document.querySelector('#account-role').textContent") == "Заблокирован"

        b.switch(admin_tab)
        b.click("#show-bans")
        button = f'#case-list button[data-id="{case["id"]}"]'
        b.wait(f"document.querySelector('{button}')?.getClientRects().length")
        b.click(button)
        b.wait("document.querySelector('#review-form').getClientRects().length")
        select(b, "#decision", "lift")
        b.fill("#comment", "Проверка завершена")
        snapshot(b, screenshot / "reviews.png")
        confirm(b, "#save-review")
        wait_for(lambda: request("GET", "/me", access=black_key)[2]["banned"] is False)
        assert request("GET", f"/games/{game_id}")[2]["winner"] == "white"
        assert "Проверка завершена" not in str(request("GET", f"/games/{game_id}")[2]["messages"])

        b.click("#direct-ban")
        b.fill("#ban-user", black)
        b.fill("#comment", "Нарушение правил")
        select(b, "#decision", "temporary")
        b.js("document.querySelector('#deadline').value = '2099-01-10T15:00'")
        confirm(b, "#save-review")
        wait_for(lambda: request("GET", "/me", access=black_key)[2]["banned"])
        select(b, "#case-filter", "active")
        b.fill("#case-search", black)
        b.wait(f"document.querySelector('#case-name').textContent.includes('{black}')")
        assert b.js("return document.querySelector('#decision').value === 'lift'")
        confirm(b, "#save-review")
        wait_for(lambda: not request("GET", "/me", access=black_key)[2]["banned"])
        select(b, "#case-filter", "all")
        b.wait("document.querySelectorAll('#case-list button').length === 2")
        unavailable(b, "#save-review")
        b.click(button)
        b.click("#view-game")
        b.wait(f"document.querySelector('#game-id').value === '{game_id}'")
        unavailable(b, "#moderate, #finish, #chat-form")

        # A role can be revoked in another tab while the admin controls are visible.
        assert request("PATCH", "/users/" + admin, access=os.environ["CHECKERS_ADMIN_TOKEN"],
                       body={"role": "registrar"})[0] == 200
        b.click("#show-bans")
        b.wait("!document.querySelector('#bans').open && document.querySelector('#account').hidden")
        unavailable(b, "#save-user, #show-bans")
        assert b.js("return !sessionStorage.getItem('mini-checkers:account')")
        print("PASS Firefox: registration, keys, logout, moderator ban, admin decisions and role revocation")


if __name__ == "__main__":
    from test_ui import run_browser

    if not os.environ.get("CHECKERS_ADMIN_TOKEN"):
        raise SystemExit("Set CHECKERS_ADMIN_TOKEN for role checks")
    run_browser(role_checks)
