const $ = id => document.getElementById(id);

export function setupStaff({ request, run, message, roleName, refresh }) {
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
    $("report").close();
    $("ban-form").reset();
    $("issued-key").close();
    userMode(false);
  }

  return { render, reset };
}
