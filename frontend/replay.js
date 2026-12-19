"use strict";

function squareName([row, col]) {
  return "abcdefgh"[col] + (8 - row);
}

// The API numbers each jump. The viewer steps through complete turns.
class MoveHistory {
  initial = preview;
  turns = [];
  count = 0;
  cursor = null;
  loading = false;
  failed = false;

  get reviewing() { return this.cursor !== null; }
  get index() { return this.cursor ?? this.turns.length; }
  get current() { return this.turns[this.index - 1]; }

  append(step) {
    const last = this.turns.at(-1);
    const chain = last?.side === step.side;
    if (step.move_no !== this.count + 1 || !isMove(step) ||
        (chain && (!step.capture || squareName(last.to) !== squareName(step.from)))) {
      throw new Error("Нарушен порядок ходов.");
    }
    const rows = (last?.board ?? this.initial).map(row => [...row]);
    const [r, c] = step.from;
    const [y, x] = step.to;
    const piece = rows[r][c];
    if (piece.toLowerCase() !== step.side[0] || rows[y][x] !== ".") {
      throw new Error("Ход не соответствует позиции.");
    }
    rows[r][c] = ".";
    if (step.capture) rows[step.capture[0]][step.capture[1]] = ".";
    rows[y][x] = step.promoted ? piece.toUpperCase() : piece;
    const start = chain ? last.notation : squareName(step.from);
    if (chain) this.turns.pop();
    this.turns.push({
      side: step.side, from: chain ? last.from : step.from, to: step.to,
      notation: start + (step.capture ? ":" : "-") + squareName(step.to),
      board: rows.map(row => row.join("")),
    });
    this.count++;
  }

  async sync(state) {
    let steps = state.recent_moves;
    if (!steps?.length || this.loading || this.failed || steps.at(-1).move_no <= this.count) return;
    this.loading = true;
    try {
      // Fetch only the missing prefix on entry or after a long interruption.
      while (steps[0].move_no > this.count + 1) {
        const before = steps[0].move_no;
        const page = await request(`/games/${state.game_id}/moves?before=${before}`);
        if (this !== replay) return;
        if (page.moves.at(-1)?.move_no !== before - 1) throw new Error("Пропущены ходы.");
        steps = page.moves.concat(steps);
      }
      for (const step of steps) {
        if (step.move_no > this.count) this.append(step);
      }
      drawMoves(this.turns);
    } catch (error) {
      if (this !== replay) return;
      this.failed = true;
      if (error.status === 429) showRequestError(error);
    } finally {
      this.loading = false;
    }
    renderReplay();
    if (state !== game) this.sync(game);
  }
}

function drawMoves(turns) {
  const list = $("move-list");
  list.replaceChildren();
  turns.forEach((turn, index) => {
    if (index % 2 === 0) {
      const number = document.createElement("span");
      number.textContent = index / 2 + 1;
      list.append(number);
    }
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.turn = index + 1;
    // Wrap long captures between jumps so each square stays readable.
    for (const square of turn.notation.split(":")) {
      if (button.hasChildNodes()) button.append(":", document.createElement("wbr"));
      button.append(square);
    }
    button.setAttribute("aria-label", `${sideName[turn.side]}, ${turn.notation}`);
    list.append(button);
  });
}

function renderReplay() {
  const visible = replay && $("lobby").hidden;
  const total = replay?.turns.length ?? 0;
  $("history").hidden = !visible || !(total || replay.loading || replay.failed);
  $("retry-history").hidden = !replay?.failed;
  $("history-note").textContent = replay?.failed ? "Не удалось загрузить ходы." :
    replay?.loading ? "Загружаем ходы…" : "";
  $("match").hidden = !$("lobby").hidden || Boolean(replay?.reviewing);
  $("id-details").hidden = Boolean(replay?.reviewing);
  $("return-live").hidden = !replay?.reviewing;
  $("return-live").disabled = busy;
  $("return-label").textContent = game?.status === "finished" ? "К финальной позиции" : "Вернуться к игре";
  $("replay-controls").hidden = !visible || !total;
  if ($("replay-controls").hidden) return;
  const index = replay.index;
  $("replay-index").textContent = `${index} / ${total}`;
  $("replay-first").disabled = $("replay-prev").disabled = busy || index === 0;
  $("replay-last").disabled = $("replay-next").disabled = busy || index === total;
  const list = $("move-list");
  const current = list.querySelector(`[data-turn="${index}"]`);
  list.querySelector("[aria-current]")?.removeAttribute("aria-current");
  if (!current) {
    list.scrollTop = 0;
    return;
  }
  current.setAttribute("aria-current", "step");
  list.scrollTop = current.offsetTop - (list.clientHeight - current.offsetHeight) / 2;
}

function browse(index) {
  if (busy || !replay || index < 0 || index > replay.turns.length || index === replay.index) return;
  replay.cursor = index === replay.turns.length ? null : index;
  selected = canMove() && game.capture_from ? [...game.capture_from] : null;
  render();
}

function setupReplay() {
  $("move-list").onclick = event => {
    const button = event.target.closest("button");
    if (button) browse(Number(button.dataset.turn));
  };
  $("retry-history").onclick = () => {
    replay.failed = false;
    replay.sync(game);
    renderReplay();
  };
  $("replay-first").onclick = () => browse(0);
  $("replay-prev").onclick = () => browse(replay.index - 1);
  $("replay-next").onclick = () => browse(replay.index + 1);
  $("replay-last").onclick = $("return-live").onclick = () => browse(replay.turns.length);
  const keys = { ArrowLeft: "prev", ArrowRight: "next", Home: "first", End: "last" };
  document.addEventListener("keydown", event => {
    if (!Object.hasOwn(keys, event.key) || $("replay-controls").hidden || event.defaultPrevented ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.target.isContentEditable ||
        event.target.closest("input, textarea, select, dialog, #chat-log")) return;
    event.preventDefault();
    $("replay-" + keys[event.key]).click();
  });
}
