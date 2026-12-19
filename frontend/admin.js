"use strict";

const $ = id => document.getElementById(id);
const accountKey = "mini-checkers:account";
const roleName = { player: "Игрок", moderator: "Модератор", registrar: "Регистратор", admin: "Администратор" };
const errors = {
  "a valid bearer access token is required": "Проверьте ключ учётной записи.",
  "expected a valid username and role": "Проверьте имя пользователя и роль.",
  "username already exists": "Это имя уже занято.",
  "user not found": "Пользователь не найден.",
  "an administrator cannot demote their own account": "Нельзя снять с себя роль администратора.",
  "the player has an open game or ban": "Сначала завершите открытые партии или снимите блокировку.",
  "game or player unavailable for a ban": "Проверьте имя игрока и действующие блокировки.",
  "invalid ban decision": "Проверьте решение и срок блокировки.",
  "expected a future deadline": "Укажите будущую дату окончания блокировки.",
  "ban not found": "Дело не найдено.",
  "ban already reviewed or inactive": "Дело уже закрыто. Обновите список.",
};
let account;
let users = [];
let cases = [];
let current = null;

function message(text, tone = "") {
  $("message").textContent = text;
  $("message").className = tone;
}

async function run(action) {
  if ($("workspace").inert) return;
  $("workspace").inert = $("login").disabled = $("logout").disabled = true;
  message("");
  try {
    await action();
  } catch (error) {
    if (!account) $("login-form").hidden = false;
    message(error.message, "error");
  } finally {
    $("workspace").inert = $("login").disabled = $("logout").disabled = false;
  }
}

async function request(path, method = "GET", body, key = account.key) {
  const headers = { Authorization: "Bearer " + key };
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch("/api" + path, {
    method, headers, body: JSON.stringify(body), cache: "no-store", signal: AbortSignal.timeout(12000),
  }).catch(() => {
    throw new Error("Сервер не ответил. Обновите список перед повтором действия.");
  });
  if (response.status === 429) {
    throw new Error("Слишком много запросов. Повторите через " + (response.headers.get("Retry-After") || 60) + " с.");
  }
  const data = await response.json().catch(() => ({}));
  if (response.ok) return data;
  if (account && [401, 403].includes(response.status)) {
    logout();
    throw new Error("Права изменились. Войдите ещё раз.");
  }
  throw new Error(errors[data.error] || "Ошибка сервера (HTTP " + response.status + ").");
}

function logout() {
  account = current = null;
  users = [];
  cases = [];
  for (const key of Object.keys(sessionStorage)) {
    if (key.startsWith("mini-checkers:")) sessionStorage.removeItem(key);
  }
  $("issued-key").close();
  for (const form of document.forms) form.reset();
  $("user-search").value = $("case-search").value = "";
  $("role-filter").selectedIndex = $("case-filter").selectedIndex = 0;
  for (const id of ["account-name", "account-role", "user-list", "case-list",
                    "user-count", "case-count", "case-name", "case-info",
                    "case-history", "case-reason"]) $(id).replaceChildren();
  $("account").hidden = $("workspace").hidden = true;
  $("login-form").hidden = false;
  $("account-token").focus();
  message("");
}

async function login(key, profile) {
  if (!/^[a-f0-9]{64}$/.test(key)) throw new Error("Проверьте ключ учётной записи.");
  profile ??= await request("/me", "GET", undefined, key);
  const admin = profile.role === "admin";
  if ((!admin && profile.role !== "registrar") || profile.banned) {
    throw new Error("Доступ только для администратора и регистратора.");
  }
  const previous = sessionStorage.getItem(accountKey);
  if (previous && previous !== key) {
    if (!window.confirm("Сменить аккаунт? Ключи партий в этой вкладке будут удалены.")) return;
    logout();
  }
  sessionStorage.setItem(accountKey, key);
  account = { ...profile, key };
  $("login-form").reset();
  $("login-form").hidden = true;
  $("account").hidden = $("workspace").hidden = false;
  $("account-name").textContent = account.username;
  $("account-role").textContent = roleName[account.role];
  $("sections").hidden = $("directory").hidden = $("role-field").hidden = !admin;
  $("users").classList.toggle("registration", !admin);
  await openSection(false);
}

async function openSection(bans) {
  $("users").hidden = bans;
  $("bans").hidden = !bans;
  $("show-bans").setAttribute("aria-pressed", String(bans));
  $("show-users").setAttribute("aria-pressed", String(!bans));
  if (bans) {
    cases = await request("/bans");
    showCases();
  } else {
    editUser(null);
    if (account.role === "admin") {
      users = await request("/users");
      showUsers();
    }
  }
}

$("logout").onclick = logout;
$("login-form").onsubmit = event => {
  event.preventDefault();
  run(() => login($("account-token").value.trim()));
};
$("show-users").onclick = () => run(() => openSection(false));
$("show-bans").onclick = () => run(() => openSection(true));
$("reload").onclick = () => run(() => openSection(!$("bans").hidden));

function tableRow(values) {
  const row = document.createElement("tr");
  for (const value of values) row.insertCell().textContent = value;
  return row;
}

function showUsers() {
  const name = $("user-search").value.trim().toLowerCase();
  const role = $("role-filter").value;
  const matches = users.filter(user => user.username.includes(name) && (!role || (user.role || "none") === role));
  $("user-count").textContent = matches.length;
  $("empty-users").hidden = matches.length > 0;
  $("user-list").replaceChildren(...matches.map(user => {
    const self = user.username === account.username;
    const status = user.banned ? "Заблокирован" : user.role ? "Активен" : "Просмотр";
    const row = tableRow([user.username, roleName[user.role] || "Без роли", status]);
    row.dataset.username = user.username;
    if (user.banned) row.cells[2].className = "error";
    const cell = row.insertCell();
    if (self) cell.textContent = "Это вы";
    else {
      const button = document.createElement("button");
      button.textContent = user.banned ? "Блокировки" : "Сменить роль";
      button.onclick = () => {
        if (user.banned) {
          $("case-search").value = user.username;
          $("case-filter").value = "active";
          run(() => openSection(true));
        } else {
          editUser(user);
          $("user-role").focus();
        }
      };
      cell.append(button);
    }
    return row;
  }));
}

function editUser(user) {
  $("user-form").reset();
  $("editor-title").textContent = user ? "Смена роли" :
    account.role === "admin" ? "Новый пользователь" : "Новый игрок";
  $("username").readOnly = Boolean(user);
  $("key-note").hidden = Boolean(user);
  $("cancel-edit").hidden = !user;
  $("save-user").textContent = user ? "Сохранить роль" : "Создать и выдать ключ";
  if (user) {
    $("username").value = user.username;
    $("user-role").value = user.role || "player";
  }
  message("");
}

$("user-search").oninput = $("role-filter").onchange = showUsers;
$("create-user").onclick = $("cancel-edit").onclick = () => {
  editUser(null);
  $("username").focus();
};
$("user-form").onsubmit = event => {
  event.preventDefault();
  const editing = $("username").readOnly;
  const username = $("username").value;
  const role = account.role === "admin" ? $("user-role").value : "player";
  if ((editing || role !== "player") &&
      !window.confirm(`Назначить пользователю ${username} роль «${roleName[role]}»?`)) return;
  run(async () => {
    if (editing) {
      await request("/users/" + username, "PATCH", { role });
      users.find(user => user.username === username).role = role;
      editUser(null);
      message(`Роль пользователя ${username} изменена на «${roleName[role]}».`);
    } else {
      const user = await request("/users", "POST", { username, role });
      $("key-owner").textContent = user.username + " · " + roleName[user.role];
      $("new-key").value = user.access_token;
      $("issued-key").showModal();
      $("user-form").reset();
      if (account.role !== "admin") return;
      users.push({ username, role, banned: false });
      users.sort((a, b) => a.username.localeCompare(b.username));
    }
    showUsers();
  });
};

$("copy-key").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("new-key").value);
    $("copy-key").textContent = "Скопировано";
  } catch {
    $("new-key").select();
    $("copy-key").textContent = "Нажмите Ctrl+C";
  }
};
$("close-key").onclick = () => $("issued-key").close();
$("issued-key").onclose = () => {
  $("new-key").value = "";
  $("key-owner").textContent = "";
  $("copy-key").textContent = "Скопировать";
};

const statusName = {
  pending: "На рассмотрении", temporary: "Временная", permanent: "Бессрочная",
  expired: "Срок истёк", lifted: "Снята",
};
const date = value => new Date(value).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" });
const active = row => row.status !== "expired" && row.status !== "lifted";

const form = $("review-form");
const decision = $("decision");

function duration() {
  const temporary = decision.value === "temporary";
  $("deadline-field").hidden = $("deadline").disabled = !temporary;
}
decision.onchange = duration;

// The same form handles a direct ban and a decision on an existing case.
function select(row) {
  current = row;
  for (const item of $("case-list").querySelectorAll("button")) {
    item.setAttribute("aria-pressed", String(item.dataset.id === String(row?.id)));
  }
  form.reset();
  $("case-details").hidden = !row;
  $("direct-fields").hidden = $("ban-user").disabled = Boolean(row);
  form.hidden = Boolean(row && !active(row));
  decision.options[0].hidden = !row;
  decision.value = row ? "lift" : "temporary";
  decision.disabled = Boolean(row && row.status !== "pending");
  $("comment-label").textContent = row ? "Комментарий для администраторов" : "Причина для чата";
  $("comment").required = !row;
  $("save-review").textContent = row ? "Сохранить решение" : "Заблокировать";
  duration();
  message("");
  if (!row) return;
  $("case-name").textContent = `${row.username} · №${row.id}`;
  $("case-info").textContent = `${row.issued_by} · ${date(row.created_at)}` +
    (row.expires_at && active(row) ? `\nДо ${date(row.expires_at)}` : "");
  $("case-reason").textContent = row.reason;
  $("view-game").hidden = !row.game_id;
  const history = [];
  if (row.reviewed_at) {
    const term = row.expires_at ? "до " + date(row.expires_at) : "бессрочно";
    history.push(`${row.reviewed_by} · ${date(row.reviewed_at)} · ${term}`, row.comment);
  }
  if (row.lifted_at) history.push(`${row.lifted_by} · ${date(row.lifted_at)} · Снята`, row.lift_comment);
  $("case-history").textContent = history.filter(Boolean).join("\n");
}

function showCases() {
  const filter = $("case-filter").value;
  const name = $("case-search").value.trim().toLowerCase();
  const rows = cases.filter(row => row.username.includes(name) &&
    (filter === "all" || (filter === "active" ? active(row) : row.status === filter)));
  $("case-count").textContent = rows.length;
  $("case-list").replaceChildren(...rows.map(item => {
    const row = tableRow([item.username, statusName[item.status], date(item.created_at)]);
    const button = document.createElement("button");
    button.dataset.id = item.id;
    button.textContent = "№" + item.id;
    button.onclick = () => select(item);
    row.insertCell().append(button);
    return row;
  }));
  $("empty-cases").hidden = Boolean(rows.length);
  $("empty-cases").textContent = name || filter !== "pending" ? "Нет подходящих дел" : "Нет дел на рассмотрении";
  select(rows[0] || null);
}

$("case-filter").onchange = $("case-search").oninput = showCases;
$("direct-ban").onclick = () => { select(null); $("ban-user").focus(); };
$("view-game").onclick = () => location.assign("/#" + current.game_id);

form.onsubmit = event => {
  event.preventDefault();
  const body = { decision: decision.value };
  const comment = $("comment").value.trim();
  if ([...comment].length > 300 || (!current && !comment)) {
    return message("Введите текст до 300 символов.", "error");
  }
  if (body.decision === "temporary") {
    const until = new Date($("deadline").value);
    if (!(until > Date.now())) return message("Укажите будущую дату.", "error");
    body.expires_at = until.toISOString().slice(0, 19) + "Z";
  }
  if (!current) {
    body.username = $("ban-user").value;
    body.reason = comment;
  } else if (comment) body.comment = comment;
  const name = current?.username || body.username;
  const term = body.expires_at ? "до " + date(body.expires_at) : "бессрочно";
  const question = body.decision === "lift" ? `Снять блокировку с игрока ${name}?`
    : `Заблокировать игрока ${name} ${term}?` + (current ? "" : " Все открытые партии будут завершены.");
  if (!window.confirm(question)) return;
  run(async () => {
    const updated = current ? await request(`/bans/${current.id}`, "PATCH", body)
                            : await request("/bans", "POST", body);
    cases = [updated, ...cases.filter(row => row.id !== updated.id)];
    showCases();
    message(`Дело №${updated.id} · ${updated.username} · ${statusName[updated.status]}`);
  });
};
// On a redirect the game has just called /me. The API still authorizes each action.
async function restoreSession() {
  const key = sessionStorage.getItem(accountKey);
  const profile = sessionStorage.getItem("mini-checkers:profile");
  sessionStorage.removeItem("mini-checkers:profile");
  if (key) await login(key, JSON.parse(profile));
  else $("login-form").hidden = false;
}
run(restoreSession);
// A restored tab must verify its session before exposing account data again.
window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
