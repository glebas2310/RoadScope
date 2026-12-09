const key = "roadscope-session";
const fragment = location.hash.slice(1);
if (fragment) {
  sessionStorage.setItem(key, fragment);
  history.replaceState(null, "", location.pathname + location.search);
}

export async function api(path, { method = "GET", data, binary = false } = {}) {
  const headers = { Authorization: `Bearer ${sessionStorage.getItem(key) ?? ""}` };
  if (data !== undefined) headers["Content-Type"] = binary ? "application/octet-stream" : "application/json";
  const response = await fetch(`/api/v1${path}`, {
    method, headers, body: data === undefined || binary ? data : JSON.stringify(data),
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
  PENDING: "В очереди", PREPROCESSING: "Подготовка снимка", INFERENCE: "Распознавание",
  GEO_MATCHING: "Привязка к дороге", AGGREGATING: "Подведение итогов", COMPLETED: "Завершено",
  FAILED: "Ошибка", CANCELLED: "Отменено", REJECTED: "Исключён",
};
export const done = state => ["COMPLETED", "FAILED", "CANCELLED"].includes(state);
