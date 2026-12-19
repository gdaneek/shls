"""Перемотка в Firefox у зрителя во время партии и после её завершения."""

from contextlib import ExitStack

from support import joined_game, redis, request, sql
from test_ui import run_browser


TURNS = """c3-d4 b6-c5 d4:b6 a7:c5 e3-f4 h6-g5 f4:h6 c5-b4 a3:c5 d6:b4
           g3-h4 e7-d6 f2-e3 d8-e7 d2-c3 b4:d2:f4 c1-d2 f6-g5 h4:f6:d8:a5
           f8-e7 h6:f8 f4-e3 d2:f4 b8-c7 a5:d8:g5 h8-g7 f8:b4 g7-f6 g5:e7""".split()


def cell(square):
    return [8 - int(square[1]), "abcdefgh".index(square[0])]


def check_board(b, board):
    position = """Array.from(document.querySelectorAll('#board .cell'), cell => {
        const piece = cell.querySelector('.piece');
        if (!piece) return '.';
        const side = piece.classList.contains('white') ? 'w' : 'b';
        return piece.classList.contains('king') ? side.toUpperCase() : side;
    }).join('')"""
    b.wait(f"{position} === '{''.join(board)}'")


def replay_checks(b, url):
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
        b.wait_text("#player-side", "Зритель")
        assert b.js("return document.querySelector('#chat-form').hidden && !document.querySelector('.cell:enabled')")
        assert b.js("return document.querySelector('#finish').disabled && !sessionStorage.length")
        check_board(b, boards[2])
        b.click("#replay-prev")
        check_board(b, boards[1])
        play(3)
        b.wait_text('#move-list button[data-turn="3"]', TURNS[2])
        check_board(b, boards[1])
        b.wait_text('#move-list [aria-current="step"]', TURNS[0])
        b.click("#return-live")
        check_board(b, boards[3])

        for turn in range(4, len(TURNS) + 1):
            play(turn)
        b.wait_text("#game-status", "Партия завершена")
        check_board(b, boards[-1])

        # После открытия по ссылке первые ходы доступны только из полной истории.
        b.new_tab(link)
        b.wait_text("#game-status", "Партия завершена")
        b.wait(f"document.querySelectorAll('#move-list button').length === {len(TURNS)}")
        b.click("#replay-first")
        check_board(b, boards[0])
        for position in boards[1:]:
            b.click("#replay-next")
            check_board(b, position)
        series = '#move-list button[data-turn="19"]'
        b.wait_text(series, "h4:f6:d8:a5")
        b.click(series)
        check_board(b, boards[19])
        b.click("#replay-last")
        check_board(b, boards[-1])
        assert b.js("return performance.getEntriesByType('resource').filter(e => e.name.includes('/moves')).length") == 1
        print("PASS Firefox: spectator, live updates while replaying, full history and capture chains")


if __name__ == "__main__":
    run_browser(replay_checks)
