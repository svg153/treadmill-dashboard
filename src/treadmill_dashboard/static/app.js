"use strict";

const $ = (id) => document.getElementById(id);

const STATUS_LABELS = {
  running: ["En marcha", "running"],
  paused: ["Pausada", "warning"],
  starting: ["Arrancando…", "warning"],
  safety_key: ["Llave de seguridad fuera", "warning"],
  idle: ["Lista", "idle"],
  stopped: ["Detenida", "idle"],
  calibrating: ["Calibrando", "warning"],
  error: ["Error", "error"],
  unknown: ["Desconocido", "offline"],
  unavailable: ["Sin conexión", "offline"],
};

const ERROR_MESSAGES = {
  confirmation_required: "Hace falta confirmación para esta acción.",
  safety_key_missing: "Coloca la llave roja de seguridad antes de arrancar.",
  belt_not_running: "La cinta no está en marcha.",
  treadmill_offline: "La cinta está apagada o sin conexión.",
  speed_out_of_range: "Velocidad fuera de rango (0,5–12 km/h).",
  invalid_speed: "Velocidad no válida.",
  invalid_goal: "Objetivo no válido.",
  goal_out_of_range: "El objetivo debe estar entre 1.000 y 30.000 pasos.",
  ha_error: "Home Assistant no ha aceptado la orden.",
  invalid_action: "Acción no válida.",
};

const ACHIEVEMENT_LABELS = {
  first_km: "🚶 Primer kilómetro",
  ten_k_day: "🏆 10.000 pasos en un día",
  streak_7: "🔥 Racha de 7 días",
  ten_sessions: "👟 10 sesiones",
};

let summaryData = null;
let liveData = null;
let toastTimer = null;

function showToast(message, isError = false) {
  const toast = $("toast");
  toast.textContent = message;
  toast.className = "toast" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.add("hidden"), 3500);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let payload = {};
  try {
    payload = await response.json();
  } catch (_err) {
    payload = {};
  }
  if (!response.ok) {
    const code = payload.error || `http_${response.status}`;
    throw new Error(ERROR_MESSAGES[code] || code);
  }
  return payload;
}

function formatDistance(meters) {
  if (meters === null || meters === undefined || Number.isNaN(meters)) return "—";
  if (meters >= 1000) return `${(meters / 1000).toFixed(2)} km`;
  return `${Math.round(meters)} m`;
}

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "—";
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h} h ${String(m).padStart(2, "0")} min`;
  if (m > 0) return `${m} min ${String(s).padStart(2, "0")} s`;
  return `${s} s`;
}

function formatClock(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("es-ES", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function setBadge(status) {
  const [label, cls] = STATUS_LABELS[status] || [status || "Desconocido", "offline"];
  const badge = $("status-badge");
  badge.textContent = label;
  badge.className = `badge ${cls}`;
}

function renderLive() {
  if (!liveData) return;
  const { state, online, active_session: active, last_poll: lastPoll } = liveData;
  $("offline-banner").classList.toggle("hidden", Boolean(online));
  setBadge(online ? state.status : "unavailable");
  $("speed-value").textContent = (state.speed_kmh ?? 0).toFixed(1);
  $("target-value").textContent =
    state.target_speed_kmh !== null && state.target_speed_kmh !== undefined
      ? Number(state.target_speed_kmh).toFixed(1)
      : "—";
  $("status-text").textContent = liveData.state.status || "—";
  $("updated").textContent = lastPoll ? `Actualizado ${new Date(lastPoll).toLocaleTimeString("es-ES")}` : "";

  const activeEl = $("active-session");
  if (active) {
    activeEl.textContent = `Sesión en curso: ${formatDistance(active.distance_m)} · ${formatDuration(active.duration_s)} · ${active.steps} pasos`;
  } else {
    activeEl.textContent = "";
  }

  const speedInput = $("speed-input");
  if (document.activeElement !== speedInput && state.target_speed_kmh) {
    speedInput.value = Number(state.target_speed_kmh).toFixed(1);
  }
}

function renderSummary() {
  if (!summaryData) return;
  const { totals, goal_steps: goal, streak_days: streak, level, camino, daily, achievements } = summaryData;

  $("stat-distance").textContent = formatDistance(totals.distance_m);
  $("stat-time").textContent = formatDuration(totals.duration_s);
  $("stat-steps").textContent = totals.steps.toLocaleString("es-ES");
  $("stat-calories").textContent = `${totals.calories} kcal`;

  const percent = goal > 0 ? Math.min(100, (totals.steps / goal) * 100) : 0;
  $("goal-bar").style.transform = `scaleX(${percent / 100})`;
  $("goal-text").textContent = `${totals.steps.toLocaleString("es-ES")} / ${goal.toLocaleString("es-ES")} pasos`;
  $("goal-percent").textContent = `${Math.round(percent)} %`;
  const goalInput = $("goal-input");
  if (document.activeElement !== goalInput) goalInput.value = goal;

  $("streak-value").textContent = streak;
  $("streak-text").textContent =
    streak > 0
      ? "Sigue así: mantén el objetivo diario."
      : "Cumple el objetivo diario para empezar la racha.";

  $("level-name").textContent = level.name;
  $("level-xp").textContent = level.next_xp
    ? `${level.xp} / ${level.next_xp} XP`
    : `${level.xp} XP`;
  $("level-bar").style.transform = `scaleX(${Math.max(0, Math.min(100, level.progress_percent)) / 100})`;

  $("camino-percent").textContent = `${camino.percent} %`;
  $("camino-bar").style.transform = `scaleX(${Math.max(0, Math.min(100, camino.percent)) / 100})`;
  $("camino-km").textContent = `${camino.km.toFixed(2)} / ${camino.target_km} km`;
  $("camino-left").textContent =
    camino.remaining_km > 0 ? `Quedan ${camino.remaining_km.toFixed(2)} km` : "¡Camino completado!";

  renderChart(daily);
  renderAchievements(achievements);
}

function renderChart(daily) {
  const chart = $("chart");
  chart.replaceChildren();
  const maxValue = Math.max(1, ...daily.map((day) => day.distance_m));
  for (const day of daily) {
    const item = document.createElement("div");
    item.className = "bar-item";

    const track = document.createElement("div");
    track.className = "bar-track";
    const bar = document.createElement("div");
    bar.className = "bar";
    const height = day.distance_m > 0 ? Math.max(4, (day.distance_m / maxValue) * 100) : 0;
    bar.style.transform = `scaleY(${height / 100})`;
    bar.title = `${day.date}: ${formatDistance(day.distance_m)} · ${day.steps} pasos`;
    track.appendChild(bar);

    const label = document.createElement("div");
    label.className = "bar-label";
    const parsed = new Date(`${day.date}T00:00:00`);
    label.textContent = parsed.toLocaleDateString("es-ES", { weekday: "short" }).replace(".", "");
    item.appendChild(track);
    item.appendChild(label);
    chart.appendChild(item);
  }
}

function renderAchievements(achievements) {
  const container = $("achievements");
  container.replaceChildren();
  for (const achievement of achievements) {
    const span = document.createElement("span");
    span.className = `achievement${achievement.unlocked ? " unlocked" : ""}`;
    span.textContent = ACHIEVEMENT_LABELS[achievement.key] || achievement.key;
    span.title = achievement.unlocked ? "Conseguido" : "Pendiente";
    container.appendChild(span);
  }
}

function renderSessions(sessions) {
  const body = $("sessions-body");
  body.replaceChildren();
  if (!sessions.length) {
    const row = document.createElement("tr");
    row.className = "empty-row";
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.textContent = "Aún no hay sesiones registradas.";
    row.appendChild(cell);
    body.appendChild(row);
    return;
  }
  for (const session of sessions) {
    const row = document.createElement("tr");
    const cells = [
      formatClock(session.started_at),
      formatDuration(session.duration_s),
      formatDistance(session.distance_m),
      `${session.steps}${session.steps_estimated ? " (est.)" : ""}`,
      `${session.max_speed_kmh.toFixed(1)} km/h`,
    ];
    for (const value of cells) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    }
    body.appendChild(row);
  }
}

async function refreshLive() {
  try {
    liveData = await api("/api/live");
    renderLive();
  } catch (_err) {
    liveData = null;
    $("offline-banner").classList.remove("hidden");
    setBadge("unavailable");
  }
}

async function refreshSummary() {
  try {
    summaryData = await api("/api/summary?period=day");
    renderSummary();
  } catch (_err) {
    /* live banner covers connectivity */
  }
}

async function refreshSessions() {
  try {
    const data = await api("/api/sessions?limit=30");
    renderSessions(data.sessions || []);
  } catch (_err) {
    /* ignore */
  }
}

async function control(action) {
  let confirmText = null;
  if (action === "start") {
    confirmText =
      "¿Arrancar la cinta? Comprueba que la llave roja está puesta y que estás junto a la cinta.";
  } else if (action === "stop") {
    confirmText = "¿Parar la cinta?";
  }
  if (confirmText && !window.confirm(confirmText)) return;
  try {
    await api("/api/control", {
      method: "POST",
      body: JSON.stringify({ action, confirm: true }),
    });
    showToast(action === "start" ? "Arranque enviado" : action === "stop" ? "Parada enviada" : "Pausa enviada");
    setTimeout(refreshLive, 500);
  } catch (err) {
    showToast(err.message, true);
  }
}

$("btn-start").addEventListener("click", () => control("start"));
$("btn-pause").addEventListener("click", () => control("pause"));
$("btn-stop").addEventListener("click", () => control("stop"));

$("speed-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const speed = Number($("speed-input").value);
  if (!Number.isFinite(speed)) {
    showToast("Velocidad no válida.", true);
    return;
  }
  if (!window.confirm(`¿Cambiar la velocidad a ${speed.toFixed(1)} km/h?`)) return;
  try {
    await api("/api/speed", {
      method: "POST",
      body: JSON.stringify({ speed, confirm: true }),
    });
    showToast(`Velocidad objetivo: ${speed.toFixed(1)} km/h`);
    setTimeout(refreshLive, 800);
  } catch (err) {
    showToast(err.message, true);
  }
});

$("goal-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const goal = Number($("goal-input").value);
  if (!Number.isFinite(goal)) {
    showToast("Objetivo no válido.", true);
    return;
  }
  try {
    await api("/api/goal", {
      method: "POST",
      body: JSON.stringify({ goal }),
    });
    showToast("Objetivo actualizado");
    setTimeout(() => {
      refreshSummary();
      refreshLive();
    }, 600);
  } catch (err) {
    showToast(err.message, true);
  }
});

refreshLive();
refreshSummary();
refreshSessions();
setInterval(refreshLive, 1000);
setInterval(refreshSummary, 10000);
setInterval(refreshSessions, 15000);
