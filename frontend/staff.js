const $ = id => document.getElementById(id);

export function setupStaff({ request, run, message, roleName, refresh }) {
  setupReviews({ request, run, message });
  let editing = false;

  function userMode(change) {
    editing = change;
    $("change-role").setAttribute("aria-pressed", String(change));
    $("create-user").setAttribute("aria-pressed", String(!change));
    $("save-user").textContent = change ? "Сохранить роль" : "Создать и выдать ключ";
    $("user-form").reset();
    message("");
  }

  $("create-user").onclick = () => userMode(false);
  $("change-role").onclick = () => userMode(true);
  $("user-form").onsubmit = event => {
    event.preventDefault();
    const username = $("username").value;
    const role = $("role-field").hidden ? "player" : $("user-role").value;
    if ((editing || role !== "player") &&
        !window.confirm(`Назначить пользователю ${username} роль «${roleName[role]}»?`)) return;
    run(async () => {
      if (editing) {
        await request(`/users/${username}`, "PATCH", { role });
        message(`Роль пользователя ${username} изменена на «${roleName[role]}».`);
      } else {
        const user = await request("/users", "POST", { username, role });
        $("key-owner").textContent = `${user.username} · ${roleName[user.role]}`;
        $("new-key").value = user.access_token;
        $("issued-key").showModal();
        message("");
      }
      $("user-form").reset();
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

  function report(game) {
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
  }
  $("cancel-ban").onclick = () => $("report").close();

  function render(role, busy, game, stale) {
    const admin = role === "admin";
    $("show-bans").hidden = !admin;
    $("show-bans").disabled = $("close-bans").disabled = busy;
    $("bans").querySelector(".cases").inert = busy;
    $("users").hidden = !admin && role !== "registrar";
    $("user-tabs").hidden = $("role-field").hidden = !admin;
    if (admin) $("lobby-title").textContent = "Пользователи";
    if (role === "registrar") $("lobby-title").textContent = "Новый игрок";
    $("judge-help").hidden = role !== "moderator";
    if (role === "moderator") $("lobby-title").textContent = "Модерация";
    const canBan = (admin || role === "moderator") && game?.status === "active" &&
      (game.players.white || game.players.black);
    $("moderate").hidden = !canBan;
    $("moderate").disabled = busy || stale;
    $("moderate").onclick = () => report(game);
    $("confirm-ban").disabled = busy || stale || !canBan;
    if ($("report").open && !canBan) $("report").close();
    for (const field of $("users").querySelectorAll("button, input, select")) field.disabled = busy;
  }

  function reset() {
    $("bans").close();
    $("report").close();
    $("ban-form").reset();
    $("issued-key").close();
    userMode(false);
  }

  return { render, reset };
}

const statusName = {
  pending: "На рассмотрении", temporary: "Временная", permanent: "Бессрочная",
  expired: "Срок истёк", lifted: "Снята",
};
const date = value => new Date(value).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" });
const active = row => row.status !== "expired" && row.status !== "lifted";

function setupReviews({ request, run, message }) {
  const dialog = $("bans");
  const form = $("review-form");
  const decision = $("decision");
  let cases = [];
  let current = null;

  function duration() {
    const temporary = decision.value === "temporary";
    $("deadline-field").hidden = $("deadline").disabled = !temporary;
  }
  decision.onchange = duration;

  // The same form handles a direct ban and a decision on an existing case.
  function select(row) {
    current = row;
    for (const item of $("case-list").children) {
      item.setAttribute("aria-pressed", String(item.dataset.id === String(row?.id)));
    }
    form.reset();
    $("empty-cases").hidden = true;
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

  function showList() {
    const filter = $("case-filter").value;
    const name = $("case-search").value.trim().toLowerCase();
    const rows = cases.filter(row => row.username.includes(name) &&
      (filter === "all" || (filter === "active" ? active(row) : row.status === filter)));
    $("case-list").replaceChildren(...rows.map(row => {
      const button = document.createElement("button");
      button.dataset.id = row.id;
      const summary = document.createElement("span");
      summary.textContent = `${statusName[row.status]} · №${row.id}`;
      button.append(row.username, summary);
      button.onclick = () => select(row);
      return button;
    }));
    if (rows.length) return select(rows[0]);
    current = null;
    $("case-details").hidden = form.hidden = true;
    $("empty-cases").hidden = false;
    $("empty-cases").textContent = name || filter !== "pending" ? "Нет подходящих дел." : "Нет дел на рассмотрении.";
    message("");
  }

  $("show-bans").onclick = () => {
    dialog.showModal();
    run(async () => {
      cases = await request("/bans");
      showList();
    });
  };
  $("case-filter").onchange = showList;
  $("case-search").oninput = showList;
  $("direct-ban").onclick = () => { select(null); $("ban-user").focus(); };
  $("close-bans").onclick = () => dialog.close();
  dialog.oncancel = event => { if ($("close-bans").disabled) event.preventDefault(); };
  dialog.onclose = () => {
    cases = [];
    current = null;
    $("case-list").replaceChildren();
    $("case-filter").value = "pending";
    $("case-search").value = "";
    form.reset();
    form.hidden = $("case-details").hidden = $("empty-cases").hidden = true;
    for (const id of ["case-name", "case-info", "case-reason", "case-history"]) $(id).textContent = "";
  };
  $("view-game").onclick = () => {
    $("connect-id").value = current.game_id;
    dialog.close();
    $("open").click();
  };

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
      showList();
      message(`Дело №${updated.id} · ${updated.username} · ${statusName[updated.status]}`);
    });
  };
}
