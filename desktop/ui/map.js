const EARTH = 6371008.8;
const MAX_LAT = 85.05112878;
const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
const radians = n => n * Math.PI / 180;

export function project([lon, lat], z) {
  const size = 256 * 2 ** z;
  const sin = Math.sin(radians(clamp(lat, -MAX_LAT, MAX_LAT)));
  return [(lon + 180) / 360 * size, (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * size];
}
export function unproject([x, y], z) {
  const size = 256 * 2 ** z;
  return [clamp(360 * x / size - 180, -180, 180), Math.atan(Math.sinh(Math.PI * (1 - 2 * y / size))) * 180 / Math.PI];
}
export function radiusRing([longitude, latitude], meters) {
  const lat = radians(latitude), lon = radians(longitude), distance = meters / EARTH;
  return Array.from({ length: 65 }, (_, i) => {
    const bearing = i / 64 * 2 * Math.PI;
    const phi = Math.asin(Math.sin(lat) * Math.cos(distance) + Math.cos(lat) * Math.sin(distance) * Math.cos(bearing));
    const lambda = lon + Math.atan2(Math.sin(bearing) * Math.sin(distance) * Math.cos(lat),
      Math.cos(distance) - Math.sin(lat) * Math.sin(phi));
    return [lambda * 180 / Math.PI, phi * 180 / Math.PI];
  });
}

export class MapView {
  constructor(onSelect, onMove, onStatus) {
    this.canvas = document.createElement("canvas");
    this.canvas.tabIndex = 0;
    this.canvas.setAttribute("aria-label", "Карта. Стрелки перемещают карту, плюс и минус меняют масштаб, Enter выбирает центр.");
    this.ctx = this.canvas.getContext("2d");
    this.center = [40.4066, 56.1291];
    this.zoom = 13;
    this.tiles = new Map();
    this.onSelect = onSelect;
    this.onMove = onMove;
    this.onStatus = onStatus;
    this.resize = new ResizeObserver(() => this.refresh());
    this.scene = {};
    this.layers = { roads: true, area: true, images: true };
    this.connectInputs();
  }

  mount(parent) {
    this.resize.disconnect();
    parent.prepend(this.canvas);
    this.resize.observe(parent);
    this.refresh();
  }

  refresh() {
    if (this.frame) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      if (this.canvas.isConnected) this.draw();
    });
  }

  go(center, zoom = this.zoom) {
    this.center = center;
    this.zoom = clamp(zoom, 2, 19);
    this.refresh();
    this.onMove(this.center, this.zoom);
  }

  zoomAt(delta, x = this.canvas.clientWidth / 2, y = this.canvas.clientHeight / 2) {
    const hold = this.coordinate(x, y);
    const z = clamp(this.zoom + delta, 2, 19);
    const before = project(hold, z);
    this.go(unproject([before[0] + this.canvas.clientWidth / 2 - x,
      before[1] + this.canvas.clientHeight / 2 - y], z), z);
  }

  origin() {
    const center = project(this.center, this.zoom);
    return [center[0] - this.canvas.clientWidth / 2, center[1] - this.canvas.clientHeight / 2];
  }

  coordinate(x, y) {
    const [left, top] = this.origin();
    return unproject([x + left, y + top], this.zoom);
  }

  screen(point) {
    const [left, top] = this.origin();
    const [x, y] = project(point, this.zoom);
    return [x - left, y - top];
  }

  connectInputs() {
    const node = this.canvas;
    let drag;
    const local = event => {
      const rect = node.getBoundingClientRect();
      return [event.clientX - rect.left, event.clientY - rect.top];
    };
    node.addEventListener("pointerdown", event => {
      if (event.button !== 0) return;
      node.setPointerCapture(event.pointerId);
      drag = { x: event.clientX, y: event.clientY, origin: project(this.center, this.zoom), moved: false };
    });
    node.addEventListener("pointermove", event => {
      if (!drag) return;
      const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
      drag.moved ||= Math.abs(dx) + Math.abs(dy) > 5;
      if (drag.moved) this.go(unproject([drag.origin[0] - dx, drag.origin[1] - dy], this.zoom));
    });
    node.addEventListener("pointercancel", () => { drag = undefined; });
    node.addEventListener("pointerup", event => {
      if (drag && !drag.moved) {
        const [x, y] = local(event);
        this.onSelect(this.coordinate(x, y), this.hit(x, y));
      }
      drag = undefined;
    });
    node.addEventListener("wheel", event => {
      event.preventDefault();
      if (this.lastWheel && performance.now() - this.lastWheel < 120) return;
      this.lastWheel = performance.now();
      this.zoomAt(event.deltaY < 0 ? 1 : -1, ...local(event));
    }, { passive: false });
    node.addEventListener("keydown", event => {
      const movement = { ArrowLeft: [-64, 0], ArrowRight: [64, 0], ArrowUp: [0, -64], ArrowDown: [0, 64] }[event.key];
      if (movement) {
        const center = project(this.center, this.zoom);
        this.go(unproject([center[0] + movement[0], center[1] + movement[1]], this.zoom));
      } else if (["+", "="].includes(event.key)) this.zoomAt(1);
      else if (event.key === "-") this.zoomAt(-1);
      else if (event.key === "Enter") this.onSelect(this.center, null);
      else return;
      event.preventDefault();
    });
  }

  hit(x, y) {
    if (this.scene.drawing) return null;
    if (this.layers.images) {
      for (const image of this.scene.images ?? []) {
        if (!image.camera) continue;
        const [a, b] = this.screen(image.camera);
        if (Math.hypot(x - a, y - b) < 9) return { image };
      }
    }
    if (this.layers.roads) {
      let best = 8, selected;
      for (const road of this.scene.roads ?? []) {
        const coords = road.coordinates.map(p => this.screen(p));
        for (let i = 1; i < coords.length; i++) {
          const [a, b] = coords[i - 1], [c, d] = coords[i];
          const dx = c - a, dy = d - b, squared = dx * dx + dy * dy;
          const t = squared ? clamp(((x - a) * dx + (y - b) * dy) / squared, 0, 1) : 0;
          const gap = Math.hypot(x - a - t * dx, y - b - t * dy);
          if (gap < best) { best = gap; selected = road; }
        }
      }
      if (selected) return { road: selected };
    }
    return null;
  }

  tile(z, x, y) {
    const limit = 2 ** z;
    if (!this.tileSource || x < 0 || y < 0 || x >= limit || y >= limit) return null;
    const key = `${z}/${x}/${y}`;
    if (this.tiles.has(key)) return this.tiles.get(key);
    const image = new Image();
    const record = { image, state: "loading" };
    this.tiles.set(key, record);
    image.onload = () => { record.state = "ready"; this.refresh(); };
    image.onerror = () => { record.state = "failed"; this.refresh(); };
    const url = this.tileSource.replace("{z}", z).replace("{x}", x).replace("{y}", y);
    if (url.startsWith("https://")) image.src = url;
    else record.state = "failed";
    if (this.tiles.size > 180) this.tiles.delete(this.tiles.keys().next().value);
    return record;
  }

  line(points, fill, stroke, width, dash = []) {
    if (!points?.length) return;
    const ctx = this.ctx;
    ctx.beginPath();
    points.forEach((p, index) => {
      const position = this.screen(p);
      if (index === 0) ctx.moveTo(...position);
      else ctx.lineTo(...position);
    });
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    ctx.setLineDash(dash);
    ctx.lineWidth = width;
    ctx.strokeStyle = stroke;
    ctx.stroke();
    ctx.setLineDash([]);
  }

  dot(point, radius, color) {
    const ctx = this.ctx;
    ctx.beginPath();
    ctx.arc(...this.screen(point), radius, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = "#11151b";
    ctx.stroke();
  }

  draw() {
    const { canvas, ctx } = this;
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(width * ratio)) canvas.width = Math.round(width * ratio);
    if (canvas.height !== Math.round(height * ratio)) canvas.height = Math.round(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.fillStyle = "#14202b";
    ctx.fillRect(0, 0, width, height);
    const [left, top] = this.origin();
    let ready = 0, loading = 0, failed = 0;
    const z = this.zoom;
    for (let x = Math.floor(left / 256); x <= Math.floor((left + width - 1) / 256); x++) {
      for (let y = Math.floor(top / 256); y <= Math.floor((top + height - 1) / 256); y++) {
        const record = this.tile(z, x, y), px = Math.round(x * 256 - left), py = Math.round(y * 256 - top);
        if (record?.state === "ready") {
          ctx.filter = "invert(.84) grayscale(.73) sepia(.16) hue-rotate(158deg) saturate(1.8) brightness(.72) contrast(1.06)";
          ctx.drawImage(record.image, px, py, 256, 256);
          ctx.filter = "none";
          ready++;
        } else {
          if (record?.state === "failed") failed++;
          if (record?.state === "loading") loading++;
          ctx.strokeStyle = "#203341";
          ctx.lineWidth = 1;
          ctx.strokeRect(px + .5, py + .5, 256, 256);
          ctx.strokeStyle = "#1b2b36";
          ctx.strokeRect(px + .5, py + .5, 128, 128);
          ctx.strokeRect(px + 128.5, py + 128.5, 128, 128);
        }
      }
    }
    if (this.layers.area) {
      this.line(this.scene.area, "#83b9f417", "#83b9f4", 2, [7, 5]);
      const preview = this.scene.preview;
      this.line(preview, preview?.length > 2 ? "#83b9f41c" : null, "#b3d9ff", 2, [4, 4]);
      for (const point of this.scene.vertices ?? []) this.dot(point, 4, "#83b9f4");
    }
    if (this.layers.roads) {
      for (const road of this.scene.roads ?? []) {
        if (road.id === this.scene.roadId) this.line(road.coordinates, null, "#b3d9ff", 7);
        const color = !road.valid_image_count ? "#a0acba" : road.observation_count ? "#f5cd7c" : "#88c7f3";
        this.line(road.coordinates, null, color, 3, road.valid_image_count ? [] : [6, 4]);
      }
    }
    if (this.layers.images) {
      for (const image of this.scene.images ?? []) {
        if (image.camera) this.dot(image.camera, image.id === this.scene.imageId ? 7 : 4, "#80d1aa");
      }
    }
    if (this.scene.center) this.dot(this.scene.center, 5, "#b3d9ff");
    const resolution = 156543.03392 * Math.cos(radians(this.center[1])) / 2 ** z;
    const base = 10 ** Math.floor(Math.log10(resolution * 90));
    const meters = Math.max(base, Math.floor(resolution * 90 / base) * base);
    this.scale = { pixels: Math.round(meters / resolution), label: meters >= 1000 ? `${meters / 1000} км` : `${meters} м` };
    this.onStatus({ ready, loading, failed });
  }
}
