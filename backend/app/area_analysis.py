"""Bounded discovery and spatial selection for automated territory surveys."""

from __future__ import annotations

import math
import gzip
import time
from io import BytesIO
from collections import defaultdict, deque
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from .geo import bounds, contains, distance, match_road
from .providers import (
    LICENSE, MAPILLARY_BOX_AREA, USER_AGENT, MapillaryError, NoCredentialRedirect,
    mapillary_http_error, mapillary_image, mapillary_list, mapillary_metadata,
    mapillary_network_error,
)

ZOOM = 14
WORLD = 1 << ZOOM
TILE_BUDGET = 64
FRAME_BUDGET = 320
TILE_HOST = "tiles.mapillary.com"
MAX_CONSECUTIVE_FAILURES = 3


def temporary_failure(error):
    return isinstance(error, MapillaryError) and error.status in (502, 503, 504)


def retry_once(operation, cancel=None):
    try:
        return operation()
    except MapillaryError as error:
        if not temporary_failure(error):
            raise
        if cancel is None:
            time.sleep(1)
        elif cancel.wait(1):
            raise
        return operation()


def tile_xy(lon, lat):
    return ((lon + 180) / 360 * WORLD,
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * WORLD / 2)


def tile_lonlat(x, y):
    return (x / WORLD * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / WORLD)))))


def span_sample(first, last, count):
    size = last - first + 1
    return [first + (2 * index + 1) * size // (2 * count) for index in range(count)]


def tile_plan(ring):
    west, south, east, north = bounds(ring)
    x0, y0 = map(math.floor, tile_xy(west, north))
    x1, y1 = map(math.floor, tile_xy(east, south))
    nx, ny = x1 - x0 + 1, y1 - y0 + 1
    limited = nx * ny > TILE_BUDGET
    cols = min(nx, TILE_BUDGET, max(1, int(math.sqrt(TILE_BUDGET * nx / ny)))) if limited else nx
    rows = min(ny, TILE_BUDGET // cols) if limited else ny
    return [(x, y) for x in span_sample(x0, x1, cols) for y in span_sample(y0, y1, rows)], limited


def tile_images(token, x, y, ring):
    import mapbox_vector_tile

    # This is the documented vector tile endpoint, not the Graph API. No redirects
    # are followed and the authenticated URL is never sent to the frontend or logs.
    url = f"https://{TILE_HOST}/maps/vtp/mly1_public/2/{ZOOM}/{x}/{y}?" + urlencode({"access_token": token})
    request = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with build_opener(NoCredentialRedirect).open(request, timeout=10) as response:
            payload = response.read(8_000_001)
    except HTTPError as exc:
        with exc:
            if exc.code in (204, 404):
                return []
            raise mapillary_http_error(exc, token) from None
    except (URLError, OSError) as exc:
        raise mapillary_network_error(exc, TILE_HOST) from None
    if not payload:
        return []
    if payload.startswith(b"\x1f\x8b"):
        try:
            with gzip.GzipFile(fileobj=BytesIO(payload)) as stream:
                payload = stream.read(8_000_001)
        except (OSError, EOFError):
            raise MapillaryError("unavailable", "Не удалось распаковать векторный тайл Mapillary.") from None
    if len(payload) > 8_000_000:
        raise MapillaryError("unavailable", "Векторный тайл Mapillary слишком велик.")
    try:
        layer = mapbox_vector_tile.decode(payload, default_options={"y_coord_down": True}).get("image")
    except Exception:
        raise MapillaryError("unavailable", "Не удалось прочитать векторный тайл Mapillary.") from None
    if not layer:
        return []
    images = []
    extent = layer["extent"]
    for feature in layer["features"]:
        geometry = feature["geometry"]
        if geometry["type"] != "Point":
            continue
        u, v = geometry["coordinates"]
        camera = tile_lonlat(x + u / extent, y + v / extent)
        if not contains(ring, camera):
            continue
        raw = feature["properties"]
        try:
            image = mapillary_metadata({**raw, "geometry": {"coordinates": camera}, "sequence": raw.get("sequence_id")})
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
        image["is_pano"] = bool(raw.get("is_pano"))
        images.append(image)
    return images


def discover_images(token, ring, cancel=None, progress=None, start=None, end=None):
    west, south, east, north = bounds(ring)
    first = None
    last_failure = None
    if (east - west) * (north - south) < MAPILLARY_BOX_AREA:
        try:
            first = mapillary_list(token, ring, start=start, end=end)
        except MapillaryError as error:
            if not temporary_failure(error):
                raise
            last_failure = error
        if first is not None and (not first["limited"] or start or end):
            return first
    plan, limited = tile_plan(ring)
    by_id = {image["id"]: image for image in (first or {}).get("images", [])}
    consecutive_failures = 0
    incomplete = False
    for index, (x, y) in enumerate(plan):
        if cancel and cancel.is_set():
            break
        if progress:
            progress(index, len(plan))
        try:
            images = retry_once(lambda: tile_images(token, x, y, ring), cancel)
        except MapillaryError as error:
            if not temporary_failure(error):
                raise
            incomplete = True
            last_failure = error
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                break
            continue
        consecutive_failures = 0
        for image in images:
            date = image["capture_at"]
            if (start and (not date or date[:10] < start)) or (end and (not date or date[:10] > end)):
                continue
            by_id.setdefault(image["id"], image)
    if incomplete and not by_id and not (cancel and cancel.is_set()):
        raise last_failure
    return {"images": sorted(by_id.values(), key=lambda image: image["capture_at"] or "", reverse=True),
            "limited": limited or incomplete, "limit": TILE_BUDGET, "tiles": len(plan)}


def road_position(camera, road):
    lon, lat = camera
    scale = math.cos(math.radians(lat))
    along = 0.0
    best = (float("inf"), 0.0)
    for a, b in zip(road["coordinates"], road["coordinates"][1:]):
        length = distance(a, b)
        if not length:
            continue
        dx, dy = (b[0] - a[0]) * scale, b[1] - a[1]
        ox, oy = (lon - a[0]) * scale, lat - a[1]
        fraction = min(1, max(0, (ox * dx + oy * dy) / (dx * dx + dy * dy)))
        best = min(best, (math.hypot(ox - fraction * dx, oy - fraction * dy), along + fraction * length))
        along += length
    return best[1]


def select_frames(images, nearby, cancel, budget=FRAME_BUDGET):
    """Keep one recent frame per 50 m of road and distribute the budget spatially."""
    groups = defaultdict(deque)
    checked = set()
    occupied = set()
    for image in images:
        if cancel.is_set():
            break
        camera = image["camera"]
        if image.get("is_pano") or not camera:
            continue
        x, y = tile_xy(*camera)
        cell = (int(x * 128), int(y * 128))
        if cell in checked:
            continue
        checked.add(cell)
        candidates = nearby(camera)
        ident, confidence = match_road(camera, image.get("heading"), candidates)
        if not ident:
            continue
        road = next(item for item in candidates if item["id"] == ident)
        position = road_position(camera, road)
        slot = (ident, int(position / 50))
        if slot in occupied:
            continue
        occupied.add(slot)
        groups[(int(x * 4), int(y * 4))].append({
            **image, "road_id": ident, "position_m": position, "location_confidence": confidence,
        })
    chosen = []
    keys = sorted(groups)
    sampled = len(keys) > budget
    if sampled:
        keys = [keys[index] for index in span_sample(0, len(keys) - 1, budget)]
    queues = deque(groups[key] for key in keys)
    while queues and len(chosen) < budget:
        group = queues.popleft()
        chosen.append(group.popleft())
        if group:
            queues.append(group)
    return chosen, sampled or bool(queues)


def download_frame(token, candidate, maximum, cancel=None):
    frame = mapillary_image(token, candidate["id"])
    url = frame.get("thumbnail", "")
    address = urlsplit(url)
    host = address.hostname or ""
    if (address.scheme != "https" or address.username or address.password or address.port not in (None, 443)
            or not (host.endswith(".fbcdn.net") or host.endswith(".cdninstagram.com"))):
        raise ValueError("Mapillary не вернул доступное изображение с разрешённого CDN.")
    if frame.get("camera_type") in ("spherical", "panorama"):
        raise ValueError("Панорамный кадр пропущен.")
    request = Request(url, headers={"User-Agent": USER_AGENT})
    content = retry_once(lambda: read_thumbnail(request, host, maximum), cancel)
    metadata = {key: frame.get(key) for key in ("source_url", "creator", "sequence", "license")}
    return content, {**metadata, "source": "mapillary", "external_id": frame["id"], "license": LICENSE}


def read_thumbnail(request, host, maximum):
    try:
        with build_opener(NoCredentialRedirect).open(request, timeout=10) as response:
            if not response.headers.get_content_type().startswith("image/"):
                raise ValueError("CDN Mapillary не вернул изображение.")
            content = response.read(maximum + 1)
    except HTTPError as exc:
        with exc:
            raise MapillaryError("limited" if exc.code == 429 else "unavailable",
                                 f"CDN Mapillary: HTTP {exc.code}.", 429 if exc.code == 429 else 502) from None
    except (URLError, OSError) as exc:
        raise mapillary_network_error(exc, host) from None
    if not content or len(content) > maximum:
        raise ValueError("Снимок Mapillary пустой или превышает допустимый размер.")
    return content
