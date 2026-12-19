"use strict";

const $ = (id) => document.getElementById(id);
const board = $("board");
const preview = [
  ".b.b.b.b", "b.b.b.b.", ".b.b.b.b", "........",
  "........", "w.w.w.w.", ".w.w.w.w", "w.w.w.w.",
];
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const sideName = { white: "Белые", black: "Чёрные" };
const roleName = { player: "Игрок", registrar: "Регистратор", moderator: "Модератор", admin: "Администратор" };
const statusName = { waiting: "Ожидание игрока", active: "Идёт игра", finished: "Партия завершена" };
const gameLink = location.origin + "/#";
const errors = {
  "a valid bearer access token is required": "Проверьте ключ учётной записи.",
  "insufficient access role": "У этой учётной записи нет прав на действие.",
  "account is banned": "Учётная запись заблокирована. Доступен только просмотр.",
  "game or player unavailable for a ban": "Проверьте статус партии и игрока. Возможно, бан уже действует.",
  "expected a side and a public reason": "Выберите игрока и укажите причину до 300 символов.",
  "game not found": "Игра не найдена. Проверьте ID.",
  "the game is not waiting for a second player": "В этой игре уже нельзя занять место. Можно открыть её для просмотра.",
  "invalid player token": "Ключ игрока недействителен. В этой вкладке нельзя управлять этим игроком.",
  "expected a message of 1 to 300 characters": "Введите сообщение длиной от 1 до 300 символов.",
  "the game is not active": "Игра ещё не началась или уже завершена.",
  "it is not your turn": "Сейчас ход соперника. Обновите доску.",
  "the game is already finished": "Игра уже завершена.",
  "the source cell does not contain your piece": "Выберите свою шашку.",
  "the target cell is not empty": "Клетка уже занята.",
  "illegal move": "Такой ход недопустим. Выберите подсвеченную клетку.",
  "capture is mandatory": "Взятие обязательно. Выберите шашку, которая может бить.",
  "continue capturing with the same piece": "Нужно продолжить бой той же шашкой.",
  "storage is temporarily unavailable": "Сервер временно не может обратиться к базе. Попробуйте обновить позже.",
  "the game was changed by another request, read it again and retry": "Состояние игры изменилось. Доска обновлена — выберите ход заново.",
};
let account = null;
let game = null;
let replay = null;
let player = null;
let selected = null;
let busy = false;
let stale = false;
const updateInterval = 3000;
let retryAt = 0;
let retryTimer;
let updates = null;

function syncStatus() {
  let text = "";
  if (game && game.status !== "finished") {
    if (document.hidden) text = "Автообновление приостановлено в скрытой вкладке.";
    else if (updates?.delay) text = `Не удалось обновить игру. Повтор через ${updates.delay / 1000} с.`;
    else if (retryAt <= Date.now()) text = `Автообновление каждые ${updateInterval / 1000} с.`;
  }
  if ($("sync-status").textContent !== text) $("sync-status").textContent = text;
}

function watchGame(delay = updateInterval) {
  const id = !document.hidden && game?.status !== "finished" && game?.game_id;
  if (updates && updates.id === id) return;
  if (updates) {
    clearTimeout(updates.timer);
    updates.controller?.abort();
    updates = null;
  }
  if (id) {
    updates = { id, delay: 0 };
    scheduleStream(updates, delay);
  }
  syncStatus();
}

function scheduleStream(watch, delay) {
  watch.timer = setTimeout(() => {
    if (retryAt > Date.now()) scheduleStream(watch, 0);
    else readUpdates(watch);
  }, Math.max(delay, retryAt - Date.now()));
}

async function* gameSnapshots(id, signal) {
  const response = await fetch(`/api/games/${id}/updates`, { cache: "no-store", signal });
  checkQuota(response);
  if (!response.ok) throw new Error();
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) return;
    // A chunk can contain part of a line or several complete snapshots.
    const lines = (pending + value).split("\n");
    pending = lines.pop();
    for (const line of lines) {
      const state = JSON.parse(line);
      if (state.game_id !== id) throw new Error();
      yield state;
    }
  }
}

async function readUpdates(watch) {
  const controller = watch.controller = new AbortController();
  const idleTimeout = () => setTimeout(() => controller.abort(), 3 * updateInterval);
  let timeout = idleTimeout();
  try {
    for await (const state of gameSnapshots(watch.id, controller.signal)) {
      if (watch !== updates) return;
      clearTimeout(timeout);
      timeout = idleTimeout();
      if (busy) continue;
      watch.delay = 0;
      if (setGame(state)) {
        render();
        if (retryAt <= Date.now()) message("");
      }
      syncStatus();
      if (game.status === "finished") return watchGame();
    }
    if (watch === updates) scheduleStream(watch, updateInterval);
  } catch (error) {
    if (updates !== watch) return;
    if (error.status === 429) {
      watch.delay = 0;
      showRequestError(error);
    } else {
      stale = true;
      selected = null;
      watch.delay = Math.min(watch.delay * 2 || updateInterval, 30000);
    }
    render();
    scheduleStream(watch, watch.delay);
  } finally {
    clearTimeout(timeout);
    controller.abort();
  }
}

document.addEventListener("visibilitychange", () => watchGame(0));

// Credentials stay in this tab, never in URLs, HTML, logs or localStorage.
function storageRead(key) {
  try { return sessionStorage.getItem(key); }
  catch { $("storage-warning").hidden = false; return null; }
}

function storageWrite(key, value) {
  try { sessionStorage.setItem(key, value); }
  catch { $("storage-warning").hidden = false; }
}

function storedPlayer(id) {
  if (account?.role !== "player" || account.banned) return null;
  try {
    const value = JSON.parse(storageRead(`mini-checkers:player:${id}`));
    return value && /^[0-9a-f]{64}$/i.test(value.player_token) &&
      ["white", "black"].includes(value.side) ? value : null;
  } catch { return null; }
}

function message(text, tone = "") {
  clearTimeout(retryTimer);
  const status = document.querySelector("dialog[open] .feedback") || $("message");
  status.textContent = text;
  status.classList.toggle("error", tone === "error");
  if (tone === "error" && !$("lobby").hidden) status.scrollIntoView({ block: "nearest" });
  return status;
}

function showRequestError(error) {
  const status = message(error.message, "error");
  if (error.status !== 429) return;
  function countdown() {
    const seconds = Math.ceil((retryAt - Date.now()) / 1000);
    if (seconds > 0) {
      status.textContent = `Слишком много запросов. Повторите через ${seconds} с.`;
      retryTimer = setTimeout(countdown, 1000);
    } else {
      status.textContent = "";
      syncStatus();
    }
  }
  countdown();
}

function quotaError() {
  return Object.assign(new Error("Слишком много запросов."), { status: 429 });
}

function checkQuota(response) {
  if (response.status !== 429) return;
  const seconds = Number(response.headers.get("Retry-After"));
  retryAt = Date.now() + (seconds > 0 ? seconds : 60) * 1000;
  throw quotaError();
}

async function request(path, method = "GET", body, key = account?.key) {
  if (retryAt > Date.now()) throw quotaError();
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" || path === "/me") {
    if (!key) throw new Error("Введите ключ учётной записи.");
    headers.Authorization = `Bearer ${key}`;
  }
  if (player && method === "POST" && /\/(moves|finish|messages)$/.test(path)) {
    headers["X-Player-Token"] = player.player_token;
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(`/api${path}`, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store", signal: controller.signal,
    });
    checkQuota(response);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (account && ["a valid bearer access token is required", "insufficient access role"].includes(data.error)) {
        signOut();
        throw new Error("Права доступа изменились. Войдите ещё раз.");
      }
      if (account && data.error === "account is banned") {
        account.banned = true;
        player = selected = null;
      }
      const error = new Error(errors[data.error] || `Ошибка сервера (HTTP ${response.status}).`);
      error.status = response.status;
      throw error;
    }
    return data;
  } catch (error) {
    if (error.name === "AbortError" || error instanceof TypeError) {
      throw new Error(method === "GET" ? "Нет ответа от сервера. Автообновление повторит запрос." :
        "Нет ответа от сервера. Запрос мог выполниться: обновите игру перед повтором действия.");
    }
    throw error;
  } finally { clearTimeout(timeout); }
}

function isCell(value) {
  return Array.isArray(value) && value.length === 2 &&
    value.every((coordinate) => Number.isInteger(coordinate) && coordinate >= 0 && coordinate < 8);
}

function isBoard(value) {
  return Array.isArray(value) && value.length === 8 &&
    value.every((row) => typeof row === "string" && /^[.wbWB]{8}$/.test(row));
}

function isMove(move) {
  return isCell(move.from) && isCell(move.to) && (move.capture === null || isCell(move.capture));
}

function validateGame(value) {
  if (!uuid.test(value.game_id) || !isBoard(value.board) ||
      !value.players || !["white", "black"].every((side) =>
        value.players[side] === null || typeof value.players[side] === "string") ||
      !Array.isArray(value.messages) || typeof value.has_older !== "boolean" ||
      !Object.hasOwn(statusName, value.status) || !Object.hasOwn(sideName, value.current_turn) ||
      !Number.isInteger(value.version) || value.version < 1 ||
      (value.winner !== null && !Object.hasOwn(sideName, value.winner)) ||
      (value.capture_from !== null && !isCell(value.capture_from)) ||
      !Array.isArray(value.captured_cells) || !value.captured_cells.every(isCell) ||
      !Array.isArray(value.legal_moves) || !value.legal_moves.every(isMove)) {
    throw new Error("Сервер вернул некорректное состояние игры.");
  }
}

function setGame(value) {
  validateGame(value);
  const sameGame = game?.game_id === value.game_id;
  // Redis may briefly return an older version. Never roll back a known state.
  if (sameGame && game.version > value.version) return false;
  const changed = !sameGame || game.version !== value.version;
  const finished = sameGame && game.board && game.status !== "finished" && value.winner;
  const recovering = stale;
  if (!sameGame || !game.board) {
    replay = new MoveHistory();
    if (value.recent_moves?.length === 0) replay.initial = value.board;
    $("move-list").replaceChildren();
    $("connect-id").value = value.game_id;
    $("id-details").open = value.status === "waiting";
    $("chat-text").value = "";
  } else if ((game.messages.at(-1)?.id ?? 0) > (value.messages.at(-1)?.id ?? 0)) {
    // Chat advances independently of the board version.
    value.messages = game.messages;
    value.has_older = game.has_older;
  } else if (value.has_older) {
    // Keep previously loaded history only when it overlaps the new page.
    const start = game.messages.findIndex(item => item.id === value.messages[0]?.id);
    if (start > 0) {
      value.messages = game.messages.slice(0, start).concat(value.messages);
      value.has_older = game.has_older;
    }
  }
  game = value;
  stale = false;
  replay.sync(value);
  // Messages can change without a move. Leave the board and selection alone.
  renderChat();
  if (changed) selected = canMove() && game.capture_from ? [...game.capture_from] : null;
  // The public game ID belongs to this page. A visit to / opens the lobby.
  if (location.hash !== "#" + game.game_id) history.replaceState(null, "", "/#" + game.game_id);
  if (finished && game.players.white && game.players.black && game.players.white !== game.players.black) {
    loadLeaderboard();
  }
  return changed || recovering;
}

async function loadLeaderboard() {
  const refresh = $("reload-leaders");
  if (refresh.disabled) return;
  refresh.disabled = true;
  try {
    const leaders = await request("/leaderboard");
    const rows = leaders.map(({ username, games, wins, losses, win_rate }, index) => {
      const row = document.createElement("tr");
      for (const value of [index + 1, username, games, wins, losses, win_rate.toLocaleString("ru-RU")]) {
        row.insertCell().textContent = value;
      }
      row.cells[1].title = username;
      return row;
    });
    $("leader-rows").replaceChildren(...rows);
    $("leaderboard").hidden = !rows.length;
    $("leader-note").textContent = rows.length ? "" : "Пока нет завершённых партий между разными игроками.";
  } catch {
    $("leader-note").textContent = "Не удалось обновить таблицу. Попробуйте позже.";
  } finally {
    refresh.disabled = false;
  }
}

function canMove() {
  return game && player && game.status === "active" && game.current_turn === player.side && !stale && !replay?.reviewing;
}

function legalTarget(row, col) {
  return selected && game.legal_moves.some((move) =>
    move.from[0] === selected[0] && move.from[1] === selected[1] &&
    move.to[0] === row && move.to[1] === col);
}

function showLobby(visible) {
  $("lobby").hidden = !visible;
  $("match").hidden = visible;
  $("switch-game").textContent = visible && game ? "К партии" : "Партии";
  renderReplay();
  renderChat();
}

function chatLine({ id, username, type, text, created_at }) {
  const line = document.createElement("p");
  line.dataset.id = id;
  const time = document.createElement("time");
  time.dateTime = created_at;
  time.textContent = new Date(created_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  const author = document.createElement("b");
  if (type === "system") author.className = "system";
  author.textContent = type === "system" ? "Система" : username;
  const body = document.createElement("span");
  body.textContent = text;
  line.append(time, " ", author, " ", body);
  return line;
}

function renderChat() {
  const chat = $("chat");
  const opening = chat.hidden;
  chat.hidden = !game?.board || !$("lobby").hidden;
  if (chat.hidden) return;
  const writable = player && game.players[player.side] && game.status !== "finished";
  $("chat-form").hidden = !writable;
  $("chat-readonly").hidden = Boolean(writable);
  $("chat-send").disabled = busy || stale;
  $("chat-text").readOnly = busy || stale;
  $("chat-older").disabled = busy;
  $("chat-older").hidden = !game.has_older;

  const log = $("chat-log");
  const last = log.lastElementChild?.dataset.id;
  const sameEnd = last === game.messages.at(-1)?.id.toString();
  if (!opening && sameEnd && log.childElementCount === game.messages.length) return;
  const bottom = log.scrollHeight - log.scrollTop;
  log.replaceChildren(...game.messages.map(chatLine));
  if (opening || (!sameEnd && (game.status === "finished" || bottom <= log.clientHeight + 2))) {
    log.scrollTop = log.scrollHeight;
  } else if (sameEnd) {
    log.scrollTop = log.scrollHeight - bottom;
  }
}

function renderControls() {
  const play = account?.role === "player" && !account.banned;
  $("account").hidden = !account;
  $("account-name").textContent = account?.username || "";
  $("account-role").textContent = account?.banned ? "Заблокирован" : roleName[account?.role] || "Без роли";
  $("lobby-title").textContent = !account ? "Вход" : play ? "Новая партия" : "Просмотр партии";
  $("login-form").hidden = Boolean(account);
  $("new-game").hidden = $("join").hidden = !play;
  $("join").type = play ? "submit" : "button";
  $("join").disabled = busy || !play;
  $("watch-label").textContent = account ? "Смотреть" : "Смотреть без ключа";
  $("restricted").hidden = !account || Boolean(account.role && !account.banned);
  $("restricted").textContent = account?.banned ? errors["account is banned"] : "У этой записи пока нет роли.";
  $("management").hidden = !managesAccounts();
  $("judge-help").hidden = account?.role !== "moderator";
  if (!$("judge-help").hidden) $("lobby-title").textContent = "Модерация";
  const canBan = ["moderator", "admin"].includes(account?.role) && !account.banned &&
    game?.status === "active" && (game.players.white || game.players.black);
  $("moderate").hidden = !canBan;
  $("moderate").disabled = $("confirm-ban").disabled = !canBan || busy || stale || replay?.reviewing;
  if (!canBan) $("report").close();
  for (const id of ["login", "account-token", "logout", "create", "connect-id", "open", "switch-game"]) {
    $(id).disabled = busy;
  }
  $("invite").hidden = !game;
  $("refresh").disabled = busy || !game;
  $("copy-id").disabled = $("copy-link").disabled = busy || !game;
  $("finish").hidden = !player;
  $("finish").disabled = busy || !game || !player || stale || game.status === "finished" || replay?.reviewing;
  $("finish").textContent = game?.status === "waiting" ? "Закрыть игру" : "Сдаться";
  $("game-id").value = game?.game_id || "";
  $("player-side").textContent = player ? sideName[player.side] : (game ? "Зритель" : "—");
  $("game-status").textContent = game ? (statusName[game.status] || "Недоступно") : "Начальная позиция";
  $("game-version").textContent = game?.version ?? "";
}

function moveHint(myTurn) {
  if (replay?.reviewing) return "";
  if (stale) return "Состояние не подтверждено сервером. Нажмите «Обновить».";
  if (myTurn && game.capture_from) return "Бейте дальше той же шашкой.";
  if (selected) return "Нажмите на подсвеченную клетку.";
  if (myTurn && game.legal_moves[0]?.capture) return "Взятие обязательно. Выберите одну из бьющих шашек.";
  if (myTurn) return "Выберите шашку, которой хотите пойти.";
  if (game.status === "waiting" && player) return "Передайте ID сопернику и оставьте эту вкладку открытой.";
  return "";
}

function renderTurn(myTurn) {
  let heading = stale ? "Партия недоступна" : "Загружаем партию";
  let badge = "";
  if (replay?.reviewing) {
    heading = "Просмотр ходов";
    const turn = replay.current;
    badge = turn ? `${sideName[turn.side]} · ${turn.notation}` : "Начальная позиция";
  } else if (game?.status === "waiting") {
    heading = "Ждём соперника";
    badge = player ? "Партия создана" : "Просмотр";
  } else if (game?.status === "active" && game.capture_from) {
    heading = `Бьют ${sideName[game.current_turn].toLowerCase()}`;
    badge = myTurn ? "Продолжите бой" : "Идёт бой";
  } else if (game?.status === "active") {
    heading = `Ходят ${sideName[game.current_turn].toLowerCase()}`;
    badge = myTurn ? "Ваш ход" : (player ? "Ход соперника" : "Просмотр");
  } else if (game?.status === "finished") {
    heading = game.winner ? `Победили ${sideName[game.winner].toLowerCase()}` : "Игра закрыта";
    badge = game.finish_reason === "ban" ? "Блокировка игрока" : "Завершена";
  }
  $("turn-status").textContent = heading;
  $("turn-badge").textContent = stale ? "Обновите доску" : badge;
  $("turn-badge").classList.toggle("your-turn", Boolean(myTurn));
  $("move-hint").textContent = moveHint(myTurn);
}

function coordinate(axis, value) {
  const label = document.createElement("span");
  label.className = axis;
  label.textContent = value;
  label.setAttribute("aria-hidden", "true");
  return label;
}

function createCell(row, col, piece, myTurn) {
  const selectable = myTurn && game.legal_moves.some((move) => move.from[0] === row && move.from[1] === col);
  const target = myTurn && legalTarget(row, col);
  const captured = !replay?.reviewing && game?.captured_cells?.some((cell) => cell[0] === row && cell[1] === col);
  const active = selected?.[0] === row && selected?.[1] === col;
  const cell = document.createElement("button");
  cell.type = "button";
  cell.className = (row + col) % 2 ? "cell dark" : "cell";
  if (active) cell.classList.add("selected");
  if (target) cell.classList.add("legal");
  if (captured) cell.classList.add("captured");
  if (replay?.reviewing && replay.current) {
    const { from, to } = replay.current;
    if ([from, to].some(([r, c]) => r === row && c === col)) cell.classList.add("played");
  }
  cell.dataset.row = row;
  cell.dataset.col = col;
  cell.disabled = busy || (!selectable && !target);
  const file = "abcdefgh"[col];
  const rank = 8 - row;
  if (col === 0) cell.append(coordinate("rank", rank));
  if (row === 7) cell.append(coordinate("file", file));

  let description = "пусто";
  if (piece !== ".") {
    const white = piece.toLowerCase() === "w";
    const king = piece === "W" || piece === "B";
    description = `${white ? "белая" : "чёрная"} ${king ? "дамка" : "шашка"}`;
    if (captured) description += ", побита";
    const disc = document.createElement("span");
    disc.className = `piece ${white ? "white" : "black"}${king ? " king" : ""}`;
    if (king) disc.textContent = "Д";
    disc.setAttribute("aria-hidden", "true");
    cell.append(disc);
  }
  cell.setAttribute("aria-label", `${file}${rank}: ${description}`);
  cell.setAttribute("aria-pressed", String(active));
  return cell;
}

function renderBoard(myTurn) {
  board.setAttribute("aria-label", game ? "Доска 8 на 8" : "Начальная расстановка шашек");
  const position = replay?.reviewing ? replay.current?.board ?? replay.initial : game ? game.board : preview;
  const counts = { w: 0, b: 0 };
  const cells = [];
  for (let row = 0; row < 8; row++) {
    for (let col = 0; col < 8; col++) {
      const piece = position?.[row][col] ?? ".";
      if (piece !== ".") counts[piece.toLowerCase()]++;
      cells.push(createCell(row, col, piece, myTurn));
    }
  }
  board.replaceChildren(...cells);
  $("white-count").textContent = position ? counts.w : "—";
  $("black-count").textContent = position ? counts.b : "—";
  for (const side of ["black", "white"]) {
    const name = $(side + "-name");
    name.textContent = game?.players?.[side] || sideName[side];
    name.title = name.textContent;
    const active = replay?.reviewing ? (replay.current?.side ?? "black") !== side :
      game?.status === "active" && game.current_turn === side;
    $(side + "-side").classList.toggle("to-move", active);
  }
}

function render() {
  const myTurn = canMove();
  renderControls();
  renderReplay();
  renderChat();
  if (game) renderTurn(myTurn);
  renderBoard(myTurn);
  syncStatus();
}

async function run(action) {
  if (busy) return;
  busy = true;
  message("Подождите…");
  render();
  try { await action(); }
  catch (error) {
    if (game && !game.board) stale = true;
    showRequestError(error);
  }
  finally { busy = false; render(); watchGame(); }
}

async function refresh() {
  try { setGame(await request(`/games/${game.game_id}`)); }
  catch (error) { stale = true; throw error; }
}

function enterAsPlayer({ game_id, side, player_token, game: state }) {
  player = { side, player_token };
  storageWrite(`mini-checkers:player:${game_id}`, JSON.stringify(player));
  game = { game_id };
  showLobby(false);
  setGame(state);
  message("");
}

function managesAccounts() {
  return !account?.banned && ["admin", "registrar"].includes(account?.role);
}

async function signIn(key) {
  if (!/^[a-f0-9]{64}$/.test(key)) throw new Error("Проверьте ключ учётной записи.");
  const profile = await request("/me", "GET", undefined, key);
  const previous = storageRead("mini-checkers:account");
  if (previous && previous !== key) clearCredentials();
  account = { ...profile, key };
  storageWrite("mini-checkers:account", key);
  $("login-form").reset();
  message("");
}

function clearCredentials() {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith("mini-checkers:")) sessionStorage.removeItem(key);
    }
  } catch { $("storage-warning").hidden = false; }
}

function signOut() {
  $("report").close();
  $("ban-form").reset();
  clearCredentials();
  account = player = game = replay = selected = null;
  $("move-list").replaceChildren();
  history.replaceState(null, "", "/");
  stale = false;
  watchGame();
  $("connect-form").reset();
  $("login-form").reset();
  $("chat-text").value = "";
  $("chat-log").replaceChildren();
  showLobby(true);
  render();
  message("");
}

$("login-form").addEventListener("submit", event => {
  event.preventDefault();
  run(async () => {
    await signIn($("account-token").value.trim());
    if (managesAccounts()) {
      const { username, role } = account;
      storageWrite("mini-checkers:profile", JSON.stringify({ username, role }));
      location.replace("/admin");
    }
  });
});
$("logout").addEventListener("click", () => {
  if (account?.role === "player" && game &&
      !window.confirm("При выходе удалятся ключи всех партий в этой вкладке. Вернуться в них можно будет только зрителем. Выйти?")) return;
  signOut();
  $("account-token").focus();
});
$("reload-leaders").addEventListener("click", loadLeaderboard);
$("show-leaders").onclick = () => {
  $("leaders-dialog").append($("leaders"));
  $("leaders-dialog").showModal();
};
$("close-leaders").onclick = () => $("leaders-dialog").close();
$("leaders-dialog").onclose = () => document.querySelector("aside").append($("leaders"));
$("show-settings").onclick = () => $("settings").showModal();
$("show-rules").addEventListener("click", () => $("rules").showModal());
$("switch-game").addEventListener("click", () => {
  if (game) showLobby($("lobby").hidden);
  message("");
  ($("lobby").hidden ? $("copy-id") : account ? $("connect-id") : $("account-token")).focus();
});

$("create").addEventListener("click", () => run(async () => {
  enterAsPlayer(await request("/games", "POST"));
}));

$("connect-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("connect-id").value.trim();
  const id = (input.startsWith(gameLink) ? input.slice(gameLink.length) : input).toLowerCase();
  if (!uuid.test(id)) { message("Введите ID партии или ссылку с этого сайта.", "error"); return; }
  const joining = event.submitter?.id === "join";
  run(async () => {
    const credential = storedPlayer(id);
    if (joining && !credential) {
      return enterAsPlayer(await request(`/games/${id}/join`, "POST"));
    }
    const value = await request(`/games/${id}`);
    player = credential;
    setGame(value);
    showLobby(false);
    message("");
  });
});

$("moderate").onclick = () => {
  $("ban-form").reset();
  for (const side of ["white", "black"]) {
    const option = $("ban-side").querySelector(`[value="${side}"]`);
    const name = game.players[side];
    option.disabled = !name;
    option.textContent = `${side === "white" ? "Белые" : "Чёрные"} · ${name || "без аккаунта"}`;
  }
  $("report").showModal();
  message("");
  $("ban-form").onsubmit = event => {
    event.preventDefault();
    const side = $("ban-side").value;
    const reason = $("ban-reason").value.trim();
    if (!reason || [...reason].length > 300) return message("Укажите причину до 300 символов.", "error");
    if (!window.confirm(`Заблокировать игрока ${game.players[side]} и завершить все его партии?`)) return;
    run(async () => {
      await request(`/games/${game.game_id}/ban`, "POST", { side, reason });
      $("report").close();
      try {
        await refresh();
        message("");
      } catch {
        message("Блокировка применена. Обновите доску позже.");
      }
    });
  };
};
$("cancel-ban").onclick = () => $("report").close();

$("refresh").addEventListener("click", () => run(async () => {
  await refresh();
  message("Доска обновлена.");
}));

$("chat-older").addEventListener("click", () => run(async () => {
  const page = await request(`/games/${game.game_id}/messages?before=${game.messages[0].id}`);
  game.messages = page.messages.concat(game.messages);
  game.has_older = page.has_older;
  message("");
}));

$("chat-form").addEventListener("submit", event => {
  event.preventDefault();
  const input = $("chat-text");
  const text = input.value.trim();
  if (!text || [...text].length > 300) {
    message(errors["expected a message of 1 to 300 characters"], "error");
    return;
  }
  run(async () => {
    const sent = await request(`/games/${game.game_id}/messages`, "POST", { text });
    game.messages.push(sent);
    input.value = "";
    input.focus();
    message("");
  });
});

board.addEventListener("click", (event) => {
  const cell = event.target.closest("button.cell");
  if (!cell || cell.disabled || !canMove()) return;
  showLobby(false);
  message("");
  const row = Number(cell.dataset.row), col = Number(cell.dataset.col);
  const own = game.board[row][col].toLowerCase() === (player.side === "white" ? "w" : "b");
  if (own) {
    selected = game.capture_from ? [...game.capture_from] :
      selected?.[0] === row && selected?.[1] === col ? null : [row, col];
    render();
    board.querySelector(`[data-row="${row}"][data-col="${col}"]`).focus();
  } else if (legalTarget(row, col)) {
    const from = selected;
    run(async () => {
      try { setGame(await request(`/games/${game.game_id}/moves`, "POST", { from, to: [row, col] })); }
      catch (error) {
        if (error.status === 409) await refresh();
        else { stale = true; selected = null; }
        throw error;
      }
      message("");
    });
  }
});

$("finish").addEventListener("click", () => {
  const closing = game?.status === "waiting";
  if (!window.confirm(closing ? "Закрыть игру?" : "Сдаться? Победа будет присуждена сопернику.")) return;
  run(async () => {
    try { setGame(await request(`/games/${game.game_id}/finish`, "POST")); }
    catch (error) { stale = true; throw error; }
    message(closing ? "" : "Вы сдались.");
  });
});

$("copy-link").onclick = async () => {
  if (!game) return;
  try {
    await navigator.clipboard.writeText(gameLink + game.game_id);
    message("Ссылка скопирована.");
  } catch {
    message("Скопируйте ссылку из адресной строки браузера.");
  }
};

$("copy-id").addEventListener("click", async () => {
  if (!game) return;
  try { await navigator.clipboard.writeText(game.game_id); message("ID скопирован."); }
  catch { $("game-id").select(); message("Скопируйте выделенный ID вручную (Ctrl+C)."); }
});

function restoreSession() {
  const savedKey = storageRead("mini-checkers:account");
  const savedId = location.hash.slice(1).toLowerCase();
  if (!savedKey && !uuid.test(savedId)) return;
  run(async () => {
    if (savedKey) await signIn(savedKey);
    if (!uuid.test(savedId)) return;
    player = storedPlayer(savedId);
    // A placeholder lets refresh retry after a transient startup failure.
    game = { game_id: savedId };
    showLobby(false);
    await refresh();
    message("");
  });
}

setupReplay();
render();
loadLeaderboard();
restoreSession();
window.addEventListener("hashchange", () => location.reload());
window.addEventListener("pageshow", event => {
  if (event.persisted && storageRead("mini-checkers:account") !== (account?.key ?? null)) location.reload();
});
