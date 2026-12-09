import { connectDesktop } from "./client.js";

const params = new URLSearchParams(location.search);
const status = document.querySelector("#startup-status");
const messages = {
  spawn: "Не удалось запустить локальный сервис. Проверьте установку RoadScope и доступ к рабочей папке.",
  timeout: "Локальный сервис не запустился за 30 секунд.",
  exited: "Локальный сервис завершился. Если другое окно RoadScope уже открыто, вернитесь в него.",
  window: "Не удалось открыть интерфейс RoadScope.",
  health: "Локальный сервис запущен, но приложение не получило подтверждение готовности.",
};

function showError(reason) {
  status.textContent = messages[reason] || messages.health;
  status.setAttribute("role", "alert");
  document.querySelector("#startup-diagnostics").hidden = false;
  document.querySelector("#startup-log").textContent = params.get("log") || "";
}

const endpoint = location.hash.slice(1);
if (params.has("failed")) {
  showError(params.get("failed"));
} else if (endpoint) {
  history.replaceState(null, "", location.pathname + location.search);
  status.textContent = "Проверяется подключение к локальному сервису…";
  try {
    await connectDesktop(endpoint);
    location.replace("./index.html");
  } catch {
    showError("health");
  }
}
