"""Перемотка в Firefox у зрителя во время партии и после её завершения."""

from contextlib import ExitStack

from support import joined_game, redis, request, sql


TURNS = """c3-d4 b6-c5 d4:b6 a7:c5 e3-f4 h6-g5 f4:h6 c5-b4 a3:c5 d6:b4
           g3-h4 e7-d6 f2-e3 d8-e7 d2-c3 b4:d2:f4 c1-d2 f6-g5 h4:f6:d8:a5
           f8-e7 h6:f8 f4-e3 d2:f4 b8-c7 a5:d8:g5 h8-g7 f8:b4 g7-f6 g5:e7""".split()


def cell(square):
    return [8 - int(square[1]), "abcdefgh".index(square[0])]


def key(b, name):
    code = {"ArrowLeft": "\ue012", "ArrowRight": "\ue014", "Home": "\ue011", "End": "\ue010"}[name]
    actions = [{"type": kind, "value": code} for kind in ("keyDown", "keyUp")]
    b.command("POST", "/actions", {"actions": [{"type": "key", "id": "keyboard", "actions": actions}]})


def check_board(b, board):
    position = """Array.from(document.querySelectorAll('#board .cell'), cell => {
        const piece = cell.querySelector('.piece');
        if (!piece) return '.';
        const side = piece.classList.contains('white') ? 'w' : 'b';
        return piece.classList.contains('king') ? side.toUpperCase() : side;
    }).join('')"""
    b.wait(f"{position} === '{''.join(board)}'")


def replay_checks(b, url, _):
    with ExitStack() as cleanup:
        game, white, black = joined_game()
        cleanup.callback(redis, "DEL", f"game:{game}")
        cleanup.callback(sql, f"DELETE FROM games WHERE id = '{game}'")
        path = "/games/" + game
        link = url + "/#" + game
        boards = [request("GET", path)[2]["board"]]

        def play(turn):
            token = white if turn % 2 else black
            squares = TURNS[turn - 1].replace(":", "-").split("-")
            for start, end in zip(squares, squares[1:]):
                move = {"from": cell(start), "to": cell(end)}
                status, _, state = request("POST", path + "/moves", token, move)
                assert status == 200, (turn, start, end, status)
            boards.append(state["board"])

        play(1)
        play(2)
        b.new_tab(link)
        check_board(b, boards[2])
        b.click("#replay-prev")
        check_board(b, boards[1])
        b.wait("document.querySelector('#return-live')?.getClientRects().length")
        assert b.js("return document.querySelector('#match').hidden")
        b.click("#show-leaders")
        b.wait("document.querySelector('#leaders-dialog[open] #leaderboard')")
        b.click("#close-leaders")
        b.wait("!document.querySelector('#leaders-dialog').open")
        assert b.js("""return !document.querySelector('#leaderboard').getClientRects().length
            && !document.querySelector('#reload-leaders').getClientRects().length""")
        play(3)
        b.wait("""document.querySelector('#move-list button[data-turn="3"]')""")
        check_board(b, boards[1])
        current = '#move-list [aria-current="step"]'
        assert b.js(f"return document.querySelector('{current}')?.textContent.trim()") == "c3-d4"
        b.click("#return-live")
        check_board(b, boards[3])
        assert b.js("return document.querySelector('#match #refresh:enabled')?.getClientRects().length")

        for turn in range(4, len(TURNS) + 1):
            play(turn)
        b.wait("document.querySelector('#game-status').textContent === 'Партия завершена'")
        check_board(b, boards[-1])
        b.new_tab(link)
        b.wait("document.querySelector('#game-status').textContent === 'Партия завершена'")
        b.wait(f"document.querySelectorAll('#move-list button').length === {len(TURNS)}")
        reads = "return performance.getEntriesByType('resource').filter(e => e.name.includes('/moves')).length"
        assert b.js(reads) == 1
        b.click("#replay-first")
        check_board(b, boards[0])
        for position in boards[1:]:
            b.click("#replay-next")
            check_board(b, position)
        series = '#move-list button[data-turn="19"]'
        b.wait(f"document.querySelector('{series}')?.textContent.trim() === 'h4:f6:d8:a5'")
        b.click(series)
        check_board(b, boards[19])
        assert b.js("""return document.querySelector('.piece.king svg') &&
            document.querySelectorAll('.cell.played').length === 2 &&
            document.querySelector('#replay-controls').getBoundingClientRect().bottom <= innerHeight""")
        key(b, "ArrowLeft")
        check_board(b, boards[18])
        key(b, "ArrowRight")
        check_board(b, boards[19])
        b.click("#replay-last")
        check_board(b, boards[-1])
        b.click("#switch-game")
        b.click("#connect-id")
        key(b, "Home")
        check_board(b, boards[-1])
        b.click("#switch-game")
        key(b, "Home")
        check_board(b, boards[0])
        key(b, "End")
        check_board(b, boards[-1])
        assert b.js(reads) == 1
        print("PASS Firefox: live updates during replay, shared link, full capture turns, kings and keyboard")


if __name__ == "__main__":
    from test_ui import run_browser

    run_browser(scenario=replay_checks)
