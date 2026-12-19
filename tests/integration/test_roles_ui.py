"""Выдача ключа, смена роли, блокировка и разбор жалобы в Firefox."""

from contextlib import ExitStack
import os
import secrets

from support import redis, request, sql, wait_for
from test_ui import run_browser


def unavailable(b, selectors):
    assert b.js(f"""return [...document.querySelectorAll('{selectors}')]
        .every(el => el.disabled || !el.getClientRects().length)""")


def register(b, name, role="player"):
    b.fill("#username", name)
    if role != "player":
        b.click(f'#user-role option[value="{role}"]')
    b.click("#save-user", confirm=role != "player")
    b.wait("document.querySelector('#issued-key').open")
    key = b.js("return document.querySelector('#new-key').value")
    b.click("#close-key")
    b.wait("!document.querySelector('#issued-key').open && !document.querySelector('#new-key').value")
    return key


def role_checks(b, url):
    suffix = secrets.token_hex(5)
    names = [prefix + suffix for prefix in ("admin_", "reg_", "ref_", "white_", "black_")]
    admin, clerk, judge, white, black = names
    users = ", ".join(f"'{name}'" for name in names)
    with ExitStack() as cleanup:
        # Все изменения прав и блокировки относятся только к временным аккаунтам.
        if sql(f"SELECT count(*) FROM app_users WHERE username IN ({users})") != "0":
            raise RuntimeError("A test username is already in use")
        cleanup.callback(sql, f"DELETE FROM app_users WHERE username IN ({users})")
        cleanup.callback(sql, f"DELETE FROM user_bans WHERE username IN ({users})")
        root = os.environ["CHECKERS_ADMIN_TOKEN"]
        status, _, issued = request("POST", "/users", access=root, body={"username": admin, "role": "admin"})
        assert status == 201
        admin_tab = b.new_tab(url)
        b.login(issued["access_token"], "Администратор")
        b.wait("location.pathname === '/admin' && document.querySelector('#save-user:enabled')?.getClientRects().length")
        assert b.js("return !document.querySelector('#board, #leaderboard, #chat')")
        clerk_key = register(b, clerk, "registrar")
        judge_key = register(b, judge)
        b.fill("#user-search", judge)
        b.click(f'#user-list tr[data-username="{judge}"] button')
        b.click('#user-role option[value="moderator"]')
        b.click("#save-user", confirm=True)
        b.wait("document.querySelector('#message').textContent.includes('Модератор')")

        b.new_tab(url)
        b.login(clerk_key, "Регистратор")
        b.wait("location.pathname === '/admin' && document.querySelector('#save-user:enabled')?.getClientRects().length")
        unavailable(b, "#user-role, #directory, #show-bans")
        assert b.js("return !document.querySelector('#user-list tr')")
        white_key = register(b, white)
        black_key = register(b, black)
        b.click("#logout")
        b.fill("#account-token", black_key)
        b.click("#login")
        b.wait("document.querySelector('#message').classList.contains('error')")
        assert b.js("return document.querySelector('#workspace').hidden && !sessionStorage.getItem('mini-checkers:account')")

        status, _, game = request("POST", "/games", access=white_key)
        assert status == 201
        game_id = game["game_id"]
        cleanup.callback(redis, "DEL", f"game:{game_id}")
        cleanup.callback(sql, f"DELETE FROM games WHERE id = '{game_id}'")
        b.new_tab(url)
        b.login(black_key, "Игрок")
        b.fill("#connect-id", game_id)
        b.click("#join")
        b.wait_text("#player-side", "Чёрные")
        unavailable(b, "#management, #moderate")

        b.new_tab(url)
        b.login(judge_key, "Модератор")
        unavailable(b, "#management, #create, #join")
        b.fill("#connect-id", game_id)
        b.click("#open")
        b.wait("document.querySelector('#moderate').getClientRects().length")
        b.click("#moderate")
        b.click('#ban-side option[value="black"]')
        b.fill("#ban-reason", "Подсказки во время партии")
        b.click("#confirm-ban", confirm=True)
        b.wait("document.querySelector('#chat-log').textContent.includes('Подсказки во время партии')")
        b.new_tab(url)
        b.login(black_key, "Заблокирован")
        unavailable(b, "#create, #join, #management")

        b.switch(admin_tab)
        b.click("#show-bans")
        case, = request("GET", f"/bans?username={black}", access=issued["access_token"])[2]
        b.click(f'#case-list button[data-id="{case["id"]}"]')
        b.click('#decision option[value="lift"]')
        b.fill("#comment", "Проверка завершена")
        b.click("#save-review", confirm=True)
        wait_for(lambda: not request("GET", "/me", access=black_key)[2]["banned"])

        # Администратор теряет доступ при смене роли даже в уже открытой вкладке.
        assert request("PATCH", "/users/" + admin, access=root, body={"role": "registrar"})[0] == 200
        b.click("#show-users")
        b.wait("document.querySelector('#workspace').hidden && !sessionStorage.getItem('mini-checkers:account')")
        print("PASS Firefox: administration, registration, moderation, ban review and revoked access")


if __name__ == "__main__":
    if not os.environ.get("CHECKERS_ADMIN_TOKEN"):
        raise SystemExit("Set CHECKERS_ADMIN_TOKEN for role checks")
    run_browser(role_checks)
