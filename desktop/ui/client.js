const key = "roadscope-session";
const desktopKey = "roadscope-desktop";
const fragment = location.hash.slice(1);
if (fragment && location.origin !== "http://tauri.localhost") {
  sessionStorage.setItem(key, fragment);
  history.replaceState(null, "", location.pathname + location.search);
}

export async function connectDesktop(fragment) {
  const endpoint = new URL(fragment);
  const token = endpoint.hash.slice(1);
  if (endpoint.protocol !== "http:" || endpoint.hostname !== "127.0.0.1"
      || !endpoint.port || !/^[A-Za-z0-9_-]{43}$/.test(token)) {
    throw new Error("Некорректный адрес локального сервиса.");
  }
  const response = await fetch(endpoint.origin + "/api/v1/health", {
    headers: { Authorization: `Bearer ${token}` },
    redirect: "error",
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok || (await response.json()).status !== "ok") {
    throw new Error("Локальный сервис не подтвердил готовность.");
  }
  sessionStorage.setItem(desktopKey, JSON.stringify({ origin: endpoint.origin, token }));
}

export async function api(path, { method = "GET", data, binary = false } = {}) {
  const desktop = location.origin === "http://tauri.localhost";
  const connection = desktop ? JSON.parse(sessionStorage.getItem(desktopKey)) : null;
  if (desktop && !connection) throw new Error("Локальный сервис ещё не готов. Перезапустите RoadScope.");
  const headers = { Authorization: `Bearer ${connection?.token ?? sessionStorage.getItem(key) ?? ""}` };
  if (data !== undefined) headers["Content-Type"] = binary ? "application/octet-stream" : "application/json";
  const response = await fetch(`${connection?.origin ?? ""}/api/v1${path}`, {
    method, headers, redirect: "error", body: data === undefined || binary ? data : JSON.stringify(data),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.detail || `Ошибка HTTP ${response.status}`);
  }
  return response.headers.get("Content-Type")?.includes("application/json") ? response.json() : response.blob();
}

export const esc = (value = "") => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[character]);

const numbers = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
export const number = value => value == null ? "Нет данных" : numbers.format(value);
export const distance = value => value == null ? "Нет данных" : value < 1000 ? `${number(value)} м` : `${number(value / 1000)} км`;
export const time = value => value ? new Date(value).toLocaleString("ru-RU", { dateStyle: "medium", timeStyle: "short" }) : "Неизвестно";
export const percent = value => value == null ? "Нет данных" : `${number(value * 100)}%`;
export const statuses = {
  LOADING_ROADS: "Загрузка дорог OpenStreetMap", DISCOVERING: "Поиск снимков Mapillary",
  SELECTING: "Отбор кадров по дорожной сети", DOWNLOADING: "Загрузка снимка",
  LOADING_MODEL: "Подготовка модели",
  PENDING: "В очереди", PREPROCESSING: "Подготовка снимка", INFERENCE: "Распознавание",
  GEO_MATCHING: "Привязка к дороге", AGGREGATING: "Подведение итогов", COMPLETED: "Завершено",
  FAILED: "Ошибка", CANCELLED: "Отменено", REJECTED: "Исключён",
};
export const done = state => ["COMPLETED", "FAILED", "CANCELLED"].includes(state);
