import { api, distance, done, esc, number, percent, statuses, time } from "./client.js";
import { icon } from "./icons.js";
import { MapView, radiusRing } from "./map.js";

const $ = (selector, root = document) => root.querySelector(selector);
const main = $("#main"), inspector = $("#inspector"), dialog = $("#preview");
const state = {
  page: "map", status: null, areas: [], active: null, roads: null, images: null,
  center: null, radius: 1000, mode: "radius", vertices: [], namedPlace: "",
  busy: new Set(),
};
const navigation = [
  ["map", "map", "Карта"], ["overview", "chart", "Обзор"],
  ["history", "history", "История"], ["settings", "settings", "Настройки"],
];

function button(text, attributes = "", glyph = "", primary = false) {
  return `<button type="button" class="control${primary ? " primary" : ""}" ${attributes}>${glyph ? icon(glyph) : ""}${esc(text)}</button>`;
}
function square(label, id, glyph) {
  return `<button type="button" id="${id}" class="control square" aria-label="${label}" title="${label}">${icon(glyph)}</button>`;
}
function panel(title, glyph, body) {
  return `<section class="panel-section"><div class="panel-title">${icon(glyph)}<h2>${title}</h2></div>${body}</section>`;
}
function details(entries) {
  return `<dl class="data-list">${entries.map(([name, value]) => `<div><dt>${esc(name)}</dt><dd>${esc(value)}</dd></div>`).join("")}</dl>`;
}
function error(message) {
  return message ? `<p role="alert" class="callout error">${esc(message)}</p>` : "";
}
function heading(title, context = "", action = "") {
  return `<div class="workspace-head"><div><h1>${title}</h1>${context ? `<p class="meta">${esc(context)}</p>` : ""}</div>${action}</div>`;
}
function footer(message = "") {
  $("#footer-feedback").textContent = message;
}
function bind(selector, func, root = document, event = "click") {
  $(selector, root)?.addEventListener(event, func);
}
function busy(key) {
  return state.busy.has(key);
}
async function work(key, fn, render = renderInspector, fallback = null) {
  if (busy(key)) return;
  state.busy.add(key);
  if (fallback) fallback.textContent = "";
  render();
  try {
    return await fn();
  } catch (err) {
    if (fallback) fallback.textContent = err.message;
    else footer(err.message);
  } finally {
    state.busy.delete(key);
    render();
  }
}

const map = new MapView(
  (position, hit) => {
    if (hit?.road) {
      state.road = hit.road; state.image = null;
    } else if (hit?.image) {
      if (hit.image.local) { openLocal(hit.image.id); return; }
      state.image = hit.image; state.road = null;
    } else if (state.mode === "polygon") {
      state.areaError = "";
      if (state.vertices.length < 120) state.vertices.push(position);
    } else {
      state.center = position; state.areaError = ""; state.road = state.image = null;
    }
    updateMap();
    renderInspector();
  },
  ([lon, lat], zoom) => {
    $("#footer-location").textContent = `${lat.toFixed(5)}°, ${lon.toFixed(5)}° · z${zoom}`;
  },
  ({ ready, loading, failed }) => {
    const status = $("#tile-status");
    if (!status) return;
    const text = failed && (!loading || ready)
      ? (ready ? "Часть тайлов не загрузилась" : "Тайлы недоступны. Проверьте сеть")
      : !ready && loading ? "Загрузка карты…" : "";
    if (status.dataset.message !== text) {
      status.dataset.message = text;
      status.innerHTML = text ? `${failed ? icon("warning") : ""}<span>${text}</span>` : "";
    }
    const scale = $("#map-scale");
    if (scale && map.scale) {
      scale.style.width = `${map.scale.pixels}px`;
      scale.textContent = map.scale.label;
    }
  },
);

function updateMap() {
  map.tileSource = state.status?.tiles;
  map.scene = {
    area: state.resultsOnMap?.run.area_geojson?.coordinates[0] || state.active?.geometry?.coordinates[0],
    center: state.mode === "radius" ? state.center : null,
    preview: state.mode === "radius" && state.center ? radiusRing(state.center, state.radius)
      : state.vertices.length > 2 ? [...state.vertices, state.vertices[0]] : state.vertices,
    vertices: state.vertices, roads: state.resultsOnMap?.segments ?? state.roads ?? [],
    images: state.resultsOnMap ? state.resultsOnMap.images.map(image => ({ ...image, local: true })) : state.images?.images ?? [],
    roadId: state.road?.id, imageId: state.image?.id, drawing: state.mode === "polygon",
  };
  map.canvas.classList.toggle("drawing", state.mode === "polygon");
  map.refresh();
}
function mapillaryLabel() {
  return ({
    missing: "Токен не установлен", saved: "Токен сохранён. Требуется проверка",
    checking: "Проверка подключения", connected: "Подключено", invalid: "Неверный токен",
    forbidden: "Нет доступа к API", limited: "Ограничение запросов", network: "Ошибка сети",
    unavailable: "API временно недоступен", bad_request: "Ошибка параметров запроса",
    storage: "Ошибка хранилища Windows",
  })[state.status?.mapillary?.state] || "Статус неизвестен";
}

function renderNav() {
  $("#nav").innerHTML = navigation.map(([id, glyph, label]) =>
    `<button class="nav-button" type="button" data-page="${id}" title="${label}" aria-label="${label}" ${state.page === id ? 'aria-current="page"' : ""}>${icon(glyph)}<span>${label}</span></button>`).join("");
  $("#saved-areas").innerHTML = state.areas.length ? state.areas.map(area =>
    `<button class="saved-button" type="button" data-area="${area.id}" title="${esc(area.name)}" ${state.active?.id === area.id ? 'aria-current="true"' : ""}>${icon("pin")}<span>${esc(area.name)}</span></button>`).join("")
    : '<p class="meta">Нет сохранённых территорий</p>';
  const s = state.status;
  $("#source-status").innerHTML = s ? `
    <div class="source-mini" id="mapillary-source-status"><span class="status-dot ${s.mapillary?.state === "connected" ? "ready" : ""}"></span> Mapillary · ${mapillaryLabel()}</div>
    <div class="source-mini"><span class="status-dot ${s.model ? "ready" : ""}"></span> Модель · ${s.model ? "подключена" : "не подключена"}</div>` : "";
  $("#context").textContent = state.active?.name || "Рабочая область";
  document.querySelectorAll("[data-page]").forEach(node => node.onclick = () => go(node.dataset.page));
  document.querySelectorAll("[data-area]").forEach(node => node.onclick = () => selectArea(node.dataset.area));
}
function render() {
  renderNav();
  if (state.page === "map") renderMap();
  else if (state.page === "settings") renderSettings();
  else if (state.page === "history") renderHistory();
  else renderOverview();
  renderInspector();
}
function go(page) {
  if (state.page === page) return;
  state.page = page; footer(); render();
  if (page === "history") refreshRuns();
}
async function refreshStatus() {
  state.status = await api("/system/status");
  $("#local-dot").className = "status-dot ready";
  $("#local-label").textContent = "Локальная база";
  if (state.page === "map") {
    updateMap();
    const provider = $("#attribution");
    if (provider) provider.textContent = state.status.tile_attribution;
  }
}
async function selectArea(id) {
  const area = state.areas.find(area => area.id === id);
  if (!area) return;
  state.active = area;
  state.resultsOnMap = null;
  state.road = state.image = null;
  state.center = null;
  state.vertices = [];
  state.mode = "radius";
  state.images = null;
  state.roads = null;
  state.areaError = state.roadError = state.imageError = "";
  state.namedPlace = "";
  const ring = area.geometry.coordinates[0];
  const extent = [0, 1].map(i => (Math.max(...ring.map(p => p[i])) + Math.min(...ring.map(p => p[i]))) / 2);
  map.go(extent, Math.min(15, Math.max(9, map.zoom)));
  if (state.page !== "map") state.page = "map";
  render();
  footer();
  try {
    const roads = await api(`/segments?area_id=${id}`);
    if (state.active?.id === id) {
      state.roads = roads.length ? roads : null;
      updateMap(); renderInspector();
    }
  } catch (err) {
    footer(err.message);
  }
}
function setMode(mode) {
  state.mode = mode;
  state.center = null;
  state.vertices = [];
  state.road = state.image = null;
  state.areaError = "";
  updateMap();
  for (const node of main.querySelectorAll("[data-mode]")) node.setAttribute("aria-pressed", String(node.dataset.mode === mode));
  renderInspector();
}
function renderMap() {
  main.innerHTML = heading("Карта дорог", state.active?.name || "Рабочая область обследования") + `
    <div class="toolbar">
      <form id="search-form" role="search">
        <label class="sr-only" for="place-search">Поиск места или координат</label>
        <input id="place-search" class="field" autocomplete="off" maxlength="150" placeholder="Город, улица или координаты" aria-controls="search-results" value="${esc(state.query)}">
        <button class="control square" aria-label="Найти место" title="Найти место">${icon("search")}</button>
      </form>
      <div class="toolbar-group" role="group" aria-label="Выбор границы">
        ${button("Радиус", `data-mode="radius" aria-pressed="${state.mode === "radius"}"`, "radius")}
        ${button("Полигон", `data-mode="polygon" aria-pressed="${state.mode === "polygon"}"`, "polygon")}
      </div>
      ${state.resultsOnMap ? button("Скрыть результаты", 'id="hide-map-results"', "x") : ""}
      ${button("Анализировать территорию", 'id="analyze-territory"', "activity", true)}
    </div>
    <div class="map-stage" id="map-stage">
      <div id="tile-status" class="map-message" aria-live="polite"></div>
      <div id="search-results" class="search-list" hidden></div>
      <div class="map-tools">
        ${square("Приблизить", "zoom-in", "plus")}
        ${square("Отдалить", "zoom-out", "minus")}
        ${square("На выбранную территорию", "focus-map", "target")}
      </div>
      <details class="layers">
        <summary>Слои карты</summary>
        <label><input type="checkbox" data-layer="area" ${map.layers.area ? "checked" : ""}> Территория</label>
        <label><input type="checkbox" data-layer="roads" ${map.layers.roads ? "checked" : ""}> Дороги</label>
        <label><input type="checkbox" data-layer="images" ${map.layers.images ? "checked" : ""}> Позиции камер</label>
      </details>
      <span id="map-scale" class="scale"></span>
      <a id="attribution" class="attribution" href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">${esc(state.status?.tile_attribution || "© OpenStreetMap contributors")}</a>
    </div>`;
  map.mount($("#map-stage"));
  map.onMove(map.center, map.zoom);
  updateMap();
  bind("#zoom-in", () => map.zoomAt(1));
  bind("#analyze-territory", startTerritory);
  bind("#zoom-out", () => map.zoomAt(-1));
  bind("#hide-map-results", () => { state.resultsOnMap = state.road = null; renderMap(); renderInspector(); });
  bind("#focus-map", () => {
    if (state.center) map.go(state.center, 15);
    else if (state.active) {
      const points = state.active.geometry.coordinates[0];
      map.go([0, 1].map(i => (Math.min(...points.map(p => p[i])) + Math.max(...points.map(p => p[i]))) / 2), 14);
    } else map.go([40.4066, 56.1291], 13);
  });
  main.querySelectorAll("[data-layer]").forEach(node => node.onchange = () => {
    map.layers[node.dataset.layer] = node.checked; map.refresh();
  });
  main.querySelectorAll("[data-mode]").forEach(node => node.onclick = () => setMode(node.dataset.mode));
  bind("#search-form", search, document, "submit");
}
async function search(event) {
  event.preventDefault();
  const value = $("#place-search").value.trim();
  if (value.length < 2) return;
  state.query = value;
  const list = $("#search-results");
  list.hidden = false;
  list.innerHTML = '<p role="status">Поиск…</p>';
  const coordinates = value.match(/^(-?\d+(?:\.\d+)?)\s*[,; ]\s*(-?\d+(?:\.\d+)?)$/);
  try {
    let places;
    if (coordinates) {
      const lat = Number(coordinates[1]), lon = Number(coordinates[2]);
      if (Math.abs(lat) > 85 || Math.abs(lon) > 180) throw new Error("Координаты за пределами карты.");
      places = [{ name: `${lat.toFixed(5)}°, ${lon.toFixed(5)}°`, center: [lon, lat] }];
    } else places = await api(`/places?q=${encodeURIComponent(value)}`);
    if (state.query !== value || !list.isConnected) return;
    list.innerHTML = places.length ? places.map((p, i) =>
      `<button type="button" class="list-cell" data-place="${i}">${icon("pin")}<strong>${esc(p.name)}</strong></button>`).join("")
      : '<p role="status">Места не найдены. Уточните запрос.</p>';
    list.querySelectorAll("[data-place]").forEach(node => node.onclick = () => {
      const place = places[Number(node.dataset.place)];
      state.namedPlace = place.name;
      state.mode = "radius"; state.vertices = []; state.center = place.center;
      state.areaError = ""; state.road = state.image = null;
      list.hidden = true;
      map.go(place.center, 14);
      main.querySelectorAll("[data-mode]").forEach(mode => mode.setAttribute("aria-pressed", String(mode.dataset.mode === "radius")));
      updateMap(); renderInspector(); map.canvas.focus();
    });
    list.querySelector("button")?.focus();
  } catch (err) {
    if (list.isConnected && state.query === value) list.innerHTML = error(err.message);
  }
}
async function saveArea() {
  if (busy("area")) return;
  if ($("#radius-custom") && !$("#radius-custom").reportValidity()) return;
  const name = $("#area-name")?.value;
  const body = { name, kind: state.mode, center: state.center, radius: state.radius, vertices: state.vertices };
  state.areaError = "";
  let saved;
  await work("area", async () => {
    try {
      const area = await api("/areas", { method: "POST", data: body });
      state.areas.unshift(area);
      await selectArea(area.id);
      saved = area;
      footer("Территория сохранена");
    } catch (err) {
      state.areaError = err.message;
    }
  });
  return saved;
}
function viewMapInspector() {
  const canSave = state.mode === "radius" ? Boolean(state.center) : state.vertices.length >= 3;
  const hint = state.mode === "radius" ? "Укажите центр на карте или найдите место через поиск."
    : "Расставьте вершины по границе территории. Для сохранения нужны хотя бы три.";
  let coordinates = state.center ? `${state.center[1].toFixed(5)}°, ${state.center[0].toFixed(5)}°` : "Центр не выбран";
  if (state.mode === "polygon") coordinates = `Вершин: ${state.vertices.length}`;
  const areaSection = panel("Территория", "pin", `
    <p class="muted">${hint}</p>
    <div class="box meta numeric">${coordinates}</div>
    ${state.mode === "radius" ? `<div class="grid-two"><label class="field-label">Радиус<select class="field" id="radius-select">${[500, 1000, 3000, 5000, 10000].map(r => `<option value="${r}" ${r === state.radius ? "selected" : ""}>${distance(r)}</option>`).join("")}<option value="custom" ${[500, 1000, 3000, 5000, 10000].includes(state.radius) ? "" : "selected"}>Свой радиус</option></select></label>
      <label class="field-label">Радиус, м<input class="field numeric" id="radius-custom" type="number" min="50" max="20000" value="${state.radius}" required></label></div>`
      : state.vertices.length ? button("Убрать последнюю вершину", 'id="undo-vertex"') : ""}
    ${canSave ? `<label class="field-label">Название<input id="area-name" class="field" maxlength="150" value="${esc(state.namedPlace)}" placeholder="Территория"></label>` : ""}
    ${error(state.areaError)}
    ${button(busy("area") ? "Сохраняем…" : "Сохранить территорию", `id="save-area" ${canSave && !busy("area") ? "" : "disabled"}`, "", true)}`);
  const roadStatus = !state.active ? "Сначала сохраните территорию." : state.roads === null ? "Дорожная сеть ещё не загружена."
    : state.roads.length ? `${number(state.roads.length)} сегм. · ${distance(state.roads.reduce((total, road) => total + road.length_m, 0))}`
    : "Дороги в выбранных границах не найдены.";
  const shotStatus = !state.status?.mapillary_configured ? mapillaryLabel()
    : !state.active ? "Выберите сохранённую территорию." : state.images ? `${state.images.images.length} снимков в выбранных границах.`
      : "Поиск снимков ещё не запускался.";
  const sources = panel("Источники территории", "layers", `
    <div><h3>Дороги OpenStreetMap</h3><p class="meta">${roadStatus}</p></div>
    ${error(state.roadError)}
    <div class="actions">
      ${button(busy("roads") ? "Обработка дорог…" : "Загрузить дороги", `id="fetch-roads" ${!state.active || busy("roads") ? "disabled" : ""}`)}
      ${button("Из файла", `id="choose-roads" aria-label="Импортировать дороги из JSON Overpass" ${!state.active || busy("roads") ? "disabled" : ""}`)}
      <input type="file" id="roads-file" accept=".json,application/json" hidden>
    </div>
    <div><h3>Снимки Mapillary</h3><p class="meta">${shotStatus}</p></div>
    ${state.status?.mapillary_configured && state.active ?
      button(busy("images") ? "Поиск снимков…" : "Найти снимки", `id="fetch-images" ${busy("images") ? "disabled" : ""}`)
      : !state.status?.mapillary_configured ? button("Настроить Mapillary", 'id="settings-map"') : ""}
    ${error(state.imageError)}
    ${state.images?.limited ? '<p class="callout warning">Территория проверена частично. Для подробного поиска уменьшите границы.</p>' : ""}`);
  const segmentFrames = state.resultsOnMap?.images.filter(image => image.road_segment_id === state.road?.id) || [];
  const selected = state.road ? panel("Сегмент дороги", "route", `
      <h3>${esc(state.road.name)}</h3>
      ${details([["Тип", state.road.highway_type], ["Длина", distance(state.road.length_m)],
        ["Оценка", state.road.quality_score != null ? `${number(state.road.quality_score)} / 10` : state.road.valid_image_count ? "Не откалибрована" : "Недостаточно данных"],
        ...(state.road.valid_image_count ? [["Наблюдения", state.road.observation_count], ["Предв. индекс", number(state.road.damage_index)]] : [])])}
      <a href="https://www.openstreetmap.org/way/${esc(state.road.osm_way_id)}" target="_blank" rel="noreferrer">Открыть в OpenStreetMap</a>
      ${segmentFrames.length ? `<div class="inline-list">${segmentFrames.map(image =>
        `<button type="button" class="list-cell" data-segment-frame="${image.id}"><strong>Снимок с рамками</strong><span class="meta">${time(image.captured_at)}</span></button>`).join("")}</div>` : ""}`)
    : state.image ? panel("Снимок Mapillary", "camera", `
      ${details([["Дата", time(state.image.capture_at)], ["Автор", state.image.creator || "Не указан"]])}
      ${button("Посмотреть снимок", 'id="open-mapillary"', "camera", true)}`) : "";
  const roads = state.roads?.length ? panel("Сегменты", "route", `<div class="inline-list">${state.roads.slice(0, 300).map(road =>
    `<button class="list-cell" type="button" data-road="${road.id}" aria-pressed="${road.id === state.road?.id}"><strong>${esc(road.name)}</strong><span class="meta">${distance(road.length_m)}</span></button>`).join("")}</div>
      ${state.roads.length > 300 ? '<p class="meta">В списке первые 300. Остальные сегменты доступны на карте.</p>' : ""}`) : "";
  const images = state.images?.images.length ? panel("Съёмка", "camera", `<div class="inline-list">${state.images.images.slice(0, 300).map(image =>
    `<button class="list-cell" type="button" data-shot="${image.id}" aria-pressed="${image.id === state.image?.id}"><strong>${esc(image.creator || "Mapillary")}</strong><span class="meta">${time(image.capture_at)}</span></button>`).join("")}</div>`) : "";
  const resultLegend = state.resultsOnMap ? panel("Результаты обследования", "activity", `
    <p class="muted">Синий — обследовано, выбоины не обнаружены. Янтарный — есть детекции. Серый пунктир — недостаточно данных.</p>
    ${details([["Выбоины · оценка", number(state.resultsOnMap.pothole_count)],
                ["Обследованная длина", distance(state.resultsOnMap.observed_length_m)],
                ["Покрытие дорожной сети", percent(state.resultsOnMap.coverage)]])}
    ${button("Все результаты", 'id="return-report"')}`) : "";
  inspector.innerHTML = resultLegend + selected + areaSection + sources + images + roads;
  bind("#area-name", e => { state.namedPlace = e.target.value; }, inspector, "input");
  bind("#radius-select", e => {
    if (e.target.value === "custom") $("#radius-custom").focus();
    else {
      state.radius = Number(e.target.value); state.areaError = "";
      updateMap(); renderInspector(); $("#radius-select").focus();
    }
  }, inspector, "change");
  bind("#radius-custom", e => {
    if (!e.target.checkValidity() || !e.target.value) return;
    state.radius = Number(e.target.value); updateMap();
    $("#radius-select").value = [500, 1000, 3000, 5000, 10000].includes(state.radius) ? String(state.radius) : "custom";
  }, inspector, "input");
  bind("#undo-vertex", () => { state.vertices.pop(); updateMap(); renderInspector(); });
  bind("#save-area", saveArea);
  bind("#fetch-roads", () => fetchRoads());
  bind("#choose-roads", () => $("#roads-file").click());
  bind("#roads-file", event => {
    const [file] = event.target.files;
    if (file) fetchRoads(file);
  }, inspector, "change");
  bind("#fetch-images", fetchImages);
  bind("#return-report", () => { state.report = state.resultsOnMap; state.run = state.report.run; go("overview"); });
  inspector.querySelectorAll("[data-segment-frame]").forEach(node => node.onclick = () => openLocal(node.dataset.segmentFrame));
  bind("#settings-map", () => go("settings"));
  bind("#open-mapillary", () => openMapillary(state.image.id));
  inspector.querySelectorAll("[data-road]").forEach(node => node.onclick = () => {
    const road = state.roads.find(r => r.id === node.dataset.road);
    state.road = road; state.image = null;
    map.go(road.coordinates[Math.floor(road.coordinates.length / 2)], Math.max(map.zoom, 15)); updateMap(); renderInspector();
    $("#inspector").scrollTop = 0;
  });
  inspector.querySelectorAll("[data-shot]").forEach(node => node.onclick = () => {
    const shot = state.images.images.find(i => i.id === node.dataset.shot);
    state.image = shot; state.road = null;
    map.go(shot.camera, Math.max(map.zoom, 15)); updateMap(); renderInspector();
    $("#inspector").scrollTop = 0;
  });
}
async function fetchRoads(file) {
  const id = state.active?.id;
  if (!id) return;
  const maximum = state.status?.road_import_limit ?? 12_000_000;
  if (file && (file.size === 0 || file.size > maximum)) {
    state.roadError = `Выберите непустой JSON Overpass размером до ${maximum / 1_000_000} МБ.`;
    renderInspector();
    return;
  }
  state.roadError = "";
  await work("roads", async () => {
    try {
      const roads = await api(`/areas/${id}/roads${file ? "/import" : ""}`, {
        method: "POST", data: file, binary: Boolean(file),
      });
      if (state.active?.id === id) {
        state.roads = roads;
        state.road = roads.find(road => road.id === state.road?.id) || null;
        updateMap();
        if (file) footer(`Сегментов OpenStreetMap из файла: ${number(roads.length)}`);
      }
    } catch (err) {
      if (state.active?.id === id) state.roadError = err.message;
    }
  });
}
async function fetchImages() {
  const id = state.active?.id;
  if (!id) return;
  state.imageError = "";
  await work("images", async () => {
    try {
      const params = new URLSearchParams({ area_id: id });
      const images = await api(`/mapillary/images?${params}`);
      if (state.active?.id === id) { state.images = images; updateMap(); }
    } catch (err) {
      if (state.active?.id === id) state.imageError = err.message;
    } finally {
      await refreshMapillaryStatus();
    }
  });
}

function modal(title, body) {
  $("#preview-content").innerHTML = `<div class="dialog-head"><h2>${esc(title)}</h2>${square("Закрыть", "close-preview", "x")}</div>${body}`;
  bind("#close-preview", () => dialog.close());
  if (!dialog.open) dialog.showModal();
}
async function openMapillary(id) {
  modal("Снимок Mapillary", '<p role="status">Загрузка…</p>');
  try {
    const shot = await api(`/mapillary/images/${id}`);
    if (!dialog.open) return;
    modal("Снимок Mapillary", `${shot.thumbnail ? `<img class="preview-image" alt="Панорама или дорожный снимок Mapillary" src="${esc(shot.thumbnail)}">` : '<p class="callout warning">Mapillary не вернул предпросмотр.</p>'}
      <p class="meta"><a href="${esc(shot.source_url)}" target="_blank" rel="noreferrer">Снимок Mapillary</a>
      · ${esc(shot.creator || "Автор не указан")} · ${time(shot.capture_at)} ·
      <a href="${esc(shot.license)}" target="_blank" rel="noreferrer">CC BY-SA 4.0</a></p>`);
    $(".preview-image", dialog)?.addEventListener("error", e => {
      e.currentTarget.replaceWith(Object.assign(document.createElement("p"), {
        className: "callout warning", textContent: "Превью недоступно. Ссылка на снимок есть в подписи.",
      }));
    });
  } catch (err) {
    if (dialog.open) modal("Снимок Mapillary", error(err.message));
  } finally {
    await refreshMapillaryStatus();
  }
}

async function refreshMapillaryStatus() {
  try {
    await refreshStatus();
    renderNav();
    renderInspector();
    const feedback = $("#token-feedback");
    if (feedback) feedback.textContent = state.status.mapillary?.detail || mapillaryLabel();
  } catch {
    const feedback = $("#token-feedback");
    if (feedback) feedback.textContent = "Не удалось получить состояние локального сервиса.";
  }
}

function renderSettings() {
  const s = state.status;
  main.innerHTML = heading("Настройки", "Подключения и локальная модель") + `
    <div class="content">
      <section class="card">
        <div class="panel-title">${icon("camera")}<h2>Mapillary</h2></div>
        <p class="muted">${s?.mapillary_configured ? "Токен сохранён. Запросы к Mapillary используют защищённую запись Windows." : "Введите токен для поиска и просмотра уличных снимков."}</p>
        <form id="token-form" class="action-stack">
          <label class="field-label">Mapillary Access Token<input class="field" type="password" id="token" autocomplete="off" required></label>
          <div class="actions"><button class="control primary">Проверить и сохранить</button>
          ${s?.mapillary_configured ? button("Проверить сохранённый токен", 'id="recheck-token"') + button("Удалить токен", 'id="delete-token"') : ""}</div>
          <p class="meta" role="status" id="token-feedback">${esc(s?.mapillary?.detail || mapillaryLabel())}</p>
        </form>
      </section>
      <section class="card">
        <div class="panel-title">${icon("activity")}<h2>Детектор дефектов</h2></div>
        <p class="muted">${s?.model ? "Используется для всех новых обследований." : "Детектор недоступен. Проверьте установку RoadScope."}</p>
        ${s?.model_config ? details([
          ["Веса", s.model_config.name],
          ["Класс", `${s.model_config.metadata.class_id} — ${s.model_config.classes[0]}`],
          ["Confidence", number(s.model_config.metadata.confidence)],
          ["NMS IoU", number(s.model_config.metadata.nms)],
          ["Размер входа", `${s.model_config.metadata.size} px`],
          ["Устройство", s.model_config.metadata.device === "auto" ? "CPU / CUDA автоматически" : s.model_config.metadata.device],
        ]) : ""}

      </section>
    </div>`;
  async function checkToken(recheck) {
    const controls = [...$("#token-form").querySelectorAll("button, input")];
    const token = $("#token").value;
    controls.forEach(node => { node.disabled = true; });
    const check = api(recheck ? "/integrations/mapillary/recheck" : "/integrations/mapillary/validate",
      { method: "POST", data: recheck ? undefined : { token } });
    let pending;
    const timer = setInterval(() => { pending ??= refreshMapillaryStatus().finally(() => { pending = null; }); }, 250);
    let result;
    try {
      result = await check;
    } catch (err) {
      footer(err.message);
    } finally {
      clearInterval(timer);
      await pending;
      await refreshMapillaryStatus();
      controls.forEach(node => { node.disabled = false; });
    }
    if (result && state.page === "settings") {
      renderSettings();
      $("#token-feedback").textContent = result.image_count ? "Подключено" : "Подключено. В тестовой области снимков нет.";
      $(recheck ? "#recheck-token" : "#token")?.focus();
    }
  }
  bind("#token-form", e => {
    e.preventDefault();
    return checkToken(false);
  }, main, "submit");
  bind("#recheck-token", () => checkToken(true));
  bind("#delete-token", async () => {
    if (!confirm("Удалить сохранённый токен Mapillary?")) return;
    try {
      await api("/integrations/mapillary/token", { method: "DELETE" });
      state.images = null; state.image = null;
      await refreshStatus(); render(); footer("Токен удалён");
    } catch (err) { $("#token-feedback").textContent = err.message; }
  });
}

let watcher;
async function refreshRuns() {
  try { state.runs = await api("/analyses"); }
  catch (err) { state.historyError = err.message; }
  if (state.page === "history") renderHistory();
}
function renderHistory() {
  main.innerHTML = heading("История обследований", state.runs ? `Записей: ${state.runs.length}` : "Загрузка записей…",
    button("Новое обследование", 'id="new-survey"', "plus")) + `
    <div class="content"><section class="card">
    ${error(state.historyError)}
    ${state.runs?.length ? `<div class="table-wrap"><table>
      <thead><tr><th scope="col">Территория</th><th scope="col">Начало</th><th scope="col">Модель</th><th scope="col">Статус</th><th scope="col" class="numeric">Снимки</th></tr></thead>
      <tbody>${state.runs.map(run => `<tr><td><button type="button" class="control ghost" data-run="${run.id}">${esc(run.area_name || "Локальные снимки")}</button></td>
       <td>${time(run.started_at)}</td><td>${esc(run.model_snapshot.name)}</td><td>${statuses[run.status] ?? esc(run.status)}</td><td class="numeric">${run.processed_images} / ${run.total_images}</td></tr>`).join("")}</tbody>
      </table></div>` : state.runs ? '<p class="muted">Пока нет обследований.</p>' : '<p role="status" class="muted">Читаем историю из базы…</p>'}
    </section></div>`;
  bind("#new-survey", () => { state.run = state.report = null; go("overview"); });
  main.querySelectorAll("[data-run]").forEach(node => node.onclick = async () => {
    try {
      state.run = await api(`/analyses/${node.dataset.run}`);
      state.report = null;
      go("overview");
      watchRun(state.run.id);
    } catch (err) { footer(err.message); }
  });
}
function progress(run) {
  if (!run) return "";
  return `<div class="card">
    <div class="panel-title">${icon("activity")}<h2>${statuses[run.status] ?? esc(run.status)}</h2></div>
    ${run.total_images ? `<progress aria-label="Обработанные снимки" value="${run.processed_images}" max="${run.total_images}"></progress>
    <p class="meta" role="status">Обработано ${run.processed_images} из ${run.total_images} · Ошибок ${run.failed_images} · Исключено ${run.rejected_images}</p>`
      : done(run.status) ? "" : '<progress aria-label="Подготовка обследования"></progress>'}
    ${run.stage_detail ? `<p class="meta" role="status">${esc(run.stage_detail)}</p>` : ""}
    ${error(run.error_message)}
    ${done(run.status) ? "" : `<div class="actions">${button("Отменить обследование", 'id="cancel-run"')}</div>`}
    </div>`;
}
function reportView(report) {
  if (!report) return "";
  const count = report.pothole_count;
  const dates = report.capture_dates || [];
  const bySegment = report.segments.filter(s => s.valid_image_count > 0);
  return `<section class="card"><h2>Результаты обследования</h2>
    <div class="metrics">
      <div class="metric"><strong>${report.run.processed_images}</strong><span class="meta">Обработано · пригодно ${report.valid_images}</span></div>
      <div class="metric"><strong>${count}</strong><span class="meta">Обнаруженные выбоины · оценка</span></div>
      <div class="metric"><strong>${percent(report.coverage)}</strong><span class="meta">Покрытие дорожной сети</span></div>
    </div>
    <p class="meta">Обследованная длина: ${distance(report.observed_length_m)} · Загруженная сеть: ${distance(report.length_m)}</p>
    <p class="meta">Даты съёмки: ${dates.length ? esc(dates.join(", ")) : "нет данных"}</p>
    ${report.damage_index == null ? "" : `<p class="meta">Предварительный индекс: ${number(report.damage_index)} выбоин на км обследованной сети</p>`}
    <p class="callout warning">${report.calibrated && report.quality_score != null ? `Оценка: ${number(report.quality_score)} / 10`
      : "Оценка по шкале 0–10 не откалибрована. Повторные наблюдения одного дефекта возможны."}</p>
    ${report.run.coverage_limited ? '<p class="meta">Обследована выборка. Уменьшите область для более плотного покрытия.</p>' : ""}
    <div class="actions">
      ${button("CSV", 'data-export="csv"', "download")}
      ${button("GeoJSON", 'data-export="geojson"', "download")}
      ${report.segments.length || report.images.some(image => image.camera) ? button("Показать на карте", 'id="show-report-map"', "map") : ""}
    </div>
    </section>
    ${bySegment.length ? `<section class="card"><h2>Сегменты с наблюдениями</h2><div class="table-wrap"><table>
      <thead><tr><th scope="col">Дорога</th><th scope="col">Длина</th><th scope="col">Снимки</th><th scope="col">Предв. индекс</th></tr></thead>
      <tbody>${bySegment.map(s => `<tr><td>${esc(s.name)}</td><td>${distance(s.length_m)}</td><td>${s.valid_image_count}</td><td>${number(s.damage_index)}</td></tr>`).join("")}</tbody>
      </table></div></section>` : ""}
    <section class="card"><h2>Снимки</h2>
    ${report.images.length ? `<div class="inline-list">${report.images.map(i => {
      const found = report.detections.filter(d => d.image_id === i.id).length;
      return `<button type="button" class="list-cell" data-local="${i.id}"><strong>${esc(i.name)}</strong>
        <span class="meta">${time(i.captured_at)} · ${i.status === "COMPLETED" ? `${found} детекций` : esc(i.reason || statuses[i.status])}</span></button>`;
    }).join("")}</div>` : '<p class="muted">Снимки ещё не обработаны.</p>'}</section>`;
}
function renderOverview() {
  const s = state.status, run = state.run;
  main.innerHTML = heading("Обследование", run?.area_name || state.active?.name || "Локальные снимки", run && done(run.status)
    ? button("Новое обследование", 'id="clear-run"', "plus") : "") + `
    <div class="content">
      ${run ? progress(run) : `<section class="card">
        <div class="panel-title">${icon("camera")}<h2>Локальные снимки</h2></div>
        <p class="muted">Выберите фотографии дороги, которые можно использовать для распознавания. Для привязки снимков к сегментам нужны координаты EXIF и загруженные дороги.</p>
        ${!s?.model ? '<p class="callout warning">samdutse.pt или среда ML недоступны. Проверьте установку RoadScope.</p>' : ""}
        <form id="analysis-form" class="action-stack">
          <label class="field-label">Фотографии · до 80 файлов, 18 МБ каждый
          <input class="field" id="local-files" type="file" accept="image/jpeg,image/png,image/webp" multiple required></label>
          <div class="actions"><button class="control primary" ${s?.model ? "" : "disabled"}>Запустить анализ</button>
          ${!s?.model ? button("Открыть настройки", 'id="analysis-settings"') : ""}</div>
          <p class="meta" id="analysis-feedback" role="status"></p>
        </form>
      </section>`}
      ${reportView(state.report)}
      ${error(state.runError)}
    </div>`;
  bind("#clear-run", () => { state.run = state.report = null; state.runError = ""; renderOverview(); renderInspector(); });
  bind("#analysis-settings", () => go("settings"));
  bind("#show-report-map", showReportMap);
  bind("#analysis-form", startAnalysis, main, "submit");
  bind("#cancel-run", async e => {
    e.currentTarget.disabled = true;
    try {
      const result = await api(`/analyses/${state.run.id}/cancel`, { method: "POST" });
      footer(result.requested ? "Запрошена отмена. Текущий снимок успеет завершить обработку." : "Задание уже завершено.");
    } catch (err) { footer(err.message); }
  });
  main.querySelectorAll("[data-local]").forEach(node => node.onclick = () => openLocal(node.dataset.local));
  main.querySelectorAll("[data-export]").forEach(node => node.onclick = () => exportReport(node.dataset.export));
}
async function showReportMap() {
  const report = state.report;
  if (!report) return;
  const area = state.areas.find(item => item.id === report.run.area_id);
  if (area) await selectArea(area.id);
  else go("map");
  state.resultsOnMap = report;
  const coordinates = report.images.find(image => image.camera)?.camera;
  if (!area && coordinates) map.go(coordinates, 14);
  renderMap(); renderInspector();
}
async function startTerritory() {
  if (busy("territory")) return;
  if (state.run && !done(state.run.status)) { go("overview"); return; }
  if (!state.status?.mapillary_configured) { footer("Подключите Mapillary в настройках."); return; }
  if (!state.status?.model) { footer("Детектор samdutse.pt недоступен."); return; }
  state.busy.add("territory");
  try {
    const draft = state.mode === "radius" ? state.center : state.vertices.length >= 3;
    const area = draft ? await saveArea() : state.active;
    if (!area) { footer("Выберите центр или границы территории."); return; }
    state.run = await api("/analyses/territory", { method: "POST", data: { area_id: area.id } });
    state.report = state.resultsOnMap = null;
    state.runError = "";
    go("overview");
    watchRun(state.run.id);
  } catch (err) { footer(err.message); }
  finally { state.busy.delete("territory"); }
}
async function startAnalysis(event) {
  event.preventDefault();
  if (busy("analysis")) return;
  const files = [...$("#local-files").files], label = $("#analysis-feedback");
  if (!files.length || files.length > 80 || files.some(file => file.size > 18_000_000)) {
    label.textContent = "Проверьте количество и размер файлов.";
    return;
  }
  state.busy.add("analysis");
  const submit = event.currentTarget.querySelector("button");
  const area = state.active;
  submit.disabled = true;
  try {
    const images = [];
    for (const file of files) {
      label.textContent = `Передано ${images.length} из ${files.length}`;
      const { id } = await api("/uploads", { method: "POST", data: file, binary: true });
      images.push({ id, name: file.name });
    }
    state.report = null;
    state.runError = "";
    state.run = await api("/analyses", { method: "POST", data: { images, area_id: area?.id } });
    if (state.page === "overview") { renderOverview(); renderInspector(); }
    watchRun(state.run.id);
  } catch (err) { label.textContent = err.message; }
  finally { state.busy.delete("analysis"); submit.disabled = false; }
}
function watchRun(id) {
  clearTimeout(watcher);
  async function poll() {
    if (state.run?.id !== id) return;
    try {
      const current = await api(`/analyses/${id}`);
      if (state.run?.id !== id) return;
      const changed = JSON.stringify(state.run) !== JSON.stringify(current);
      state.run = current;
      state.runError = "";
      if (done(state.run.status)) {
        const report = await api(`/analyses/${id}/summary`);
        if (state.run?.id !== id) return;
        state.report = report;
        if (state.page === "overview" && report.run.source === "mapillary" && report.run.status === "COMPLETED") await showReportMap();
        else if (state.page === "overview") { renderOverview(); renderInspector(); }
        if (state.page === "history") refreshRuns();
        return;
      }
      if (changed && state.page === "overview") { renderOverview(); renderInspector(); }
    } catch (err) {
      state.runError = err.message;
      if (state.page === "overview") renderOverview();
    }
    if (state.run?.id === id) watcher = setTimeout(poll, 800);
  }
  poll();
}
async function exportReport(format) {
  const id = state.run?.id;
  if (!id) return;
  try {
    const blob = await api(`/exports/${id}/${format}`);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = `roadscope-${id.slice(0, 8)}.${format}`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  } catch (err) { footer(err.message); }
}
async function openLocal(id, selected) {
  const sourceReport = state.page === "map" ? state.resultsOnMap : state.report;
  const shot = sourceReport?.images.find(i => i.id === id);
  if (!shot) return;
  const detections = sourceReport.detections.filter(d => d.image_id === id);
  if (!detections.some(d => d.id === selected)) selected = detections[0]?.id;
  modal(shot.name, `<p class="meta">${esc(shot.reason || statuses[shot.status])}
    · ${time(shot.captured_at)} · Геопривязка: ${shot.road_segment_id ? percent(shot.location_confidence) : "нет надёжного совпадения"}</p>
    ${shot.source_metadata ? `<p class="meta"><a href="${esc(shot.source_metadata.source_url)}" target="_blank" rel="noreferrer">Снимок Mapillary</a>
      · ${esc(shot.source_metadata.creator || "Автор не указан")} · <a href="${esc(shot.source_metadata.license)}" target="_blank" rel="noreferrer">CC BY-SA</a></p>` : ""}
    <canvas class="preview-image" id="local-image" role="img" aria-label="Снимок с рамками детекций"></canvas>
    <p class="meta" id="preview-error"></p>
    <div id="preview-boxes">${detections.map(d => `<button type="button" class="control" data-box="${d.id}" aria-pressed="${d.id === selected}">
      ${esc(d.class_name)} · ${percent(d.confidence)}</button>`).join("")}</div><div id="review-tools" class="actions"></div>`);
  const canvas = $("#local-image");
  const previewError = $("#preview-error");
  let image;
  function draw() {
    if (!image || !canvas.isConnected) return;
    canvas.width = image.width; canvas.height = image.height;
    const ctx = canvas.getContext("2d"), scaleX = canvas.width / shot.width, scaleY = canvas.height / shot.height;
    ctx.drawImage(image, 0, 0);
    detections.forEach(d => {
      const [x1, y1, x2, y2] = d.bbox;
      ctx.strokeStyle = d.id === selected ? "#83b9f4" : "#f5cd7c";
      ctx.lineWidth = d.id === selected ? 5 : 2;
      ctx.strokeRect(x1 * scaleX, y1 * scaleY, (x2 - x1) * scaleX, (y2 - y1) * scaleY);
    });
  }
  function reviewControls() {
    const detection = detections.find(d => d.id === selected);
    if (!detection) return;
    const modes = [["confirmed", "Подтвердить"], ["false_positive", "Отметить ошибку"], ["unreviewed", "Сбросить отметку"]];
    $("#review-tools").innerHTML = modes.map(([id, name]) => button(name,
      `data-review="${id}" aria-pressed="${(detection.review_status || "unreviewed") === id}"`)).join("");
    dialog.querySelectorAll("[data-review]").forEach(node => node.onclick = async () => {
      node.disabled = true;
      try {
        await api(`/detections/${detection.id}/review`, { method: "POST", data: { status: node.dataset.review } });
        const report = await api(`/analyses/${sourceReport.run.id}/summary`);
        state.report = report;
        detection.review_status = report.detections.find(d => d.id === detection.id)?.review_status;
        if (state.resultsOnMap?.run.id === report.run.id) {
          state.resultsOnMap = report;
          state.road = report.segments.find(segment => segment.id === state.road?.id) || null;
          updateMap();
        }
        if (state.page === "overview") renderOverview();
        renderInspector(); reviewControls();
        dialog.querySelector(`[data-review="${node.dataset.review}"]`)?.focus();
      } catch (err) { previewError.textContent = err.message; }
      finally { node.disabled = false; }
    });
  }
  dialog.querySelectorAll("[data-box]").forEach(node => node.onclick = () => {
    selected = node.dataset.box;
    dialog.querySelectorAll("[data-box]").forEach(other => other.setAttribute("aria-pressed", String(other === node)));
    draw(); reviewControls();
  });
  dialog.addEventListener("close", () => {
    main.querySelector(`[data-local="${id}"]`)?.focus();
  }, { once: true });
  reviewControls();
  try {
    const blob = await api(`/previews/${id}`);
    image = await createImageBitmap(blob);
    draw();
  } catch (err) {
    canvas.hidden = true;
    previewError.textContent = err.message;
  }
}
function renderInspector() {
  if (state.page === "map") { viewMapInspector(); return; }
  const s = state.status;
  const pairs = [["Хранилище", s ? "SQLite доступна" : "Связь не установлена"],
    ["Mapillary", mapillaryLabel()],
    ["Среда ML", s?.ml_runtime ? "Доступна" : "Недоступна"], ["Модель", s?.model?.name || "Не подключена"]];
  inspector.innerHTML = state.page === "settings"
    ? panel("Состояние компонентов", "settings", details(pairs)) + panel("Источники данных", "layers",
      '<p class="muted">OpenStreetMap поставляет карту и геометрию дорог. Mapillary доступен для просмотра. Модель обрабатывает локальные снимки.</p>')
    : panel("Контекст обследования", "activity", details([
      ["Территория", state.run?.area_name || state.active?.name || "Не выбрана"],
      ["Модель", state.run?.model_snapshot.name || s?.model?.name || "Не подключена"],
      ["Источник", "Локальные снимки"], ["Калибровка", "Нет валидированной методики"],
    ])) + panel("Карта", "map",
      `<p class="muted">${state.active ? "Границы сохранены и доступны на карте." : "Для геопривязки выберите территорию и загрузите сеть дорог."}</p>${button("Перейти к карте", 'id="inspector-map"')}`);
  bind("#inspector-map", () => go("map"));
}

document.querySelectorAll("[data-icon]").forEach(element => { element.innerHTML = icon(element.dataset.icon); });
document.addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f") {
    if (dialog.open) return;
    event.preventDefault();
    go("map");
    $("#place-search")?.focus();
  } else if (event.key === "Escape" && !dialog.open) {
    const list = $("#search-results");
    if (list && !list.hidden) {
      list.hidden = true;
      $("#place-search").focus();
    } else if (state.page === "map" && state.vertices.length) {
      setMode("radius");
    }
  }
});

render();
Promise.all([refreshStatus(), api("/areas")]).then(([, areas]) => {
  state.areas = areas;
  renderNav();
  renderInspector();
}).catch(err => {
  $("#local-label").textContent = "Сервис недоступен";
  $("#local-dot").className = "status-dot warning";
  footer(err.message);
});
