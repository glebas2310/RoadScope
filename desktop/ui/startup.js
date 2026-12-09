if (new URLSearchParams(location.search).has("failed")) {
  document.querySelector("#startup-status").textContent = "Локальный сервис завершился. Закройте RoadScope и запустите заново.";
}
