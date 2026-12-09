from __future__ import annotations

import json
import math
import os
import re
import socket
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from .geo import bounds, contains, parse_roads, point

USER_AGENT = "RoadScope/0.1 (interactive Windows GIS; OpenStreetMap data)"
GEOCODER = os.environ.get("ROADSCOPE_GEOCODER", "https://nominatim.openstreetmap.org/search")
OVERPASS = os.environ.get("ROADSCOPE_OVERPASS", "https://overpass-api.de/api/interpreter")
GRAPH = "https://graph.mapillary.com"
MAPILLARY_FIELDS = ("id,geometry,computed_geometry,captured_at,compass_angle,"
                     "computed_compass_angle,sequence,creator,camera_type")
LICENSE = "https://creativecommons.org/licenses/by-sa/4.0/"
OSM_ROAD_TYPES = frozenset((
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
    "living_street", "service", "road", "motorway_link", "trunk_link", "primary_link",
    "secondary_link", "tertiary_link",
))
OSM_IMPORT_LIMIT = 12_000_000
MAPILLARY_BOX_AREA = 0.0098
MAPILLARY_BOX_LIMIT = 8
search_gate = threading.Lock()
search_last = 0.0


class ProviderError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


class NoCredentialRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, address):
        return None


def request_json(service, url, params=None, *, form=None, token=None, timeout=15):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"OAuth {token}"
    data = urlencode(form).encode() if form else None
    if params:
        url = f"{url}?{urlencode(params)}"
    request = Request(url, data=data, headers=headers)
    open_request = build_opener(NoCredentialRedirect).open if token else urlopen
    for attempt in range(2):
        try:
            with open_request(request, timeout=timeout) as response:
                return json.loads(response.read(24_000_000))
        except HTTPError as exc:
            status = exc.code
            graph_code = None
            if token and status == 400:
                try:
                    graph_code = json.loads(exc.read(8192)).get("error", {}).get("code")
                except (ValueError, TypeError, AttributeError):
                    pass
            if token and (status in (401, 403) or graph_code == 190):
                raise ProviderError(f"{service} отклонил токен. Проверьте его в настройках.", 401) from None
            if status == 429 or graph_code == 4:
                raise ProviderError(f"{service} ограничил запросы. Повторите позже.", 429) from None
            if status < 500 or attempt or service != "Mapillary":
                raise ProviderError(f"{service} ответил с ошибкой HTTP {status}.") from None
        except (URLError, TimeoutError, socket.timeout, OSError):
            raise ProviderError(f"{service} недоступен. Проверьте интернет и повторите запрос.", 503) from None
        except (ValueError, UnicodeError):
            raise ProviderError(f"{service} вернул некорректный ответ.") from None
        time.sleep(1)
    raise ProviderError(f"{service} недоступен.")


def search_places(query):
    global search_last
    with search_gate:
        time.sleep(max(0, 1 - (time.monotonic() - search_last)))
        try:
            result = request_json("Поиск OpenStreetMap", GEOCODER, {
                "q": query, "limit": 6, "format": "jsonv2", "accept-language": "ru",
            })
        finally:
            search_last = time.monotonic()
    return [{"name": item["display_name"], "center": point([item["lon"], item["lat"]]),
             "type": item.get("addresstype", item.get("type"))} for item in result]


def road_network(ring):
    west, south, east, north = bounds(ring)
    types = "|".join(sorted(OSM_ROAD_TYPES))
    query = f'[out:json][timeout:25];way["highway"~"^({types})$"]({south:.7f},{west:.7f},{north:.7f},{east:.7f});out geom;'
    result = request_json("Дорожная сеть OpenStreetMap", OVERPASS, form={"data": query}, timeout=32)
    try:
        return parse_road_export(result, ring)
    except ValueError as exc:
        raise ProviderError(str(exc)) from None


def parse_road_export(result, ring):
    if not isinstance(result, dict) or not isinstance(result.get("elements"), list):
        raise ValueError("Нужен исходный JSON Overpass с массивом elements.")
    if result.get("remark"):
        raise ValueError("Overpass вернул неполный результат. Попробуйте уменьшить область.")
    ways = {}
    for item in result["elements"]:
        if not isinstance(item, dict) or item.get("type") != "way":
            continue
        tags = item.get("tags")
        if not isinstance(tags, dict) or not isinstance(tags.get("highway"), str) or tags["highway"] not in OSM_ROAD_TYPES:
            continue
        ident = item.get("id")
        if type(ident) is not int or ident <= 0:
            raise ValueError("В файле есть дорога без действительного идентификатора OpenStreetMap.")
        source = item.get("geometry")
        if not isinstance(source, list) or len(source) < 2:
            raise ValueError("Для экспорта дорог используйте команду Overpass out geom.")
        points = []
        for position in source:
            if not isinstance(position, dict):
                raise ValueError("Файл содержит неполную геометрию дороги. Выгрузите сеть с out geom.")
            try:
                longitude, latitude = point([position.get("lon"), position.get("lat")])
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Файл содержит недопустимые координаты дороги.") from None
            points.append({"lon": longitude, "lat": latitude})
        ways[ident] = {"type": "way", "id": ident, "geometry": points,
                       "tags": {"highway": tags["highway"], "name": str(tags.get("name") or "Без названия")}}
    return parse_roads(ways.values(), ring)


def mapillary_metadata(raw):
    geometry = raw.get("computed_geometry") or raw.get("geometry") or {}
    coordinates = geometry.get("coordinates")
    camera = point(coordinates) if coordinates is not None else None
    creator = raw.get("creator") or {}
    ident = str(raw["id"])
    if not re.fullmatch(r"[0-9]{1,32}", ident):
        raise ValueError("Некорректный идентификатор снимка.")
    captured = raw.get("captured_at")
    heading = raw.get("computed_compass_angle")
    return {"id": ident, "camera": camera,
            "capture_at": datetime.fromtimestamp(captured / 1000, timezone.utc).isoformat() if captured else None,
            "sequence": raw.get("sequence"), "heading": raw.get("compass_angle") if heading is None else heading,
            "creator": creator.get("username"), "camera_type": raw.get("camera_type"),
            "source_url": f"https://www.mapillary.com/app/?pKey={ident}", "license": LICENSE}


def mapillary_boxes(ring):
    west, south, east, north = bounds(ring)
    width, height = east - west, north - south
    parts = max(1, math.ceil(width * height / MAPILLARY_BOX_AREA))
    if parts > MAPILLARY_BOX_LIMIT:
        raise ProviderError("Область слишком велика для поиска снимков Mapillary. Уменьшите радиус или полигон.", 422)
    if width >= height:
        return [(west + width * i / parts, south, west + width * (i + 1) / parts, north) for i in range(parts)]
    return [(west, south + height * i / parts, east, south + height * (i + 1) / parts) for i in range(parts)]


def mapillary_list(token, ring, limit=200, start=None, end=None):
    boxes = mapillary_boxes(ring)
    params = {"fields": MAPILLARY_FIELDS}
    if start:
        params["start_captured_at"] = start + "T00:00:00Z"
    if end:
        params["end_captured_at"] = end + "T23:59:59Z"
    images = {}
    limited = False
    quota, extra = divmod(limit, len(boxes))
    for index, box in enumerate(boxes):
        budget = quota + int(index < extra)
        if not budget:
            limited = True
            break
        request = {**params, "limit": budget, "bbox": ",".join(f"{value:.8f}" for value in box)}
        result = request_json("Mapillary", GRAPH + "/images", request, token=token)
        if not isinstance(result, dict) or not isinstance(result.get("data"), list):
            raise ProviderError("Mapillary не вернул список снимков.")
        limited |= len(result["data"]) >= budget
        for item in result["data"][:budget]:
            if not isinstance(item, dict):
                continue
            try:
                image = mapillary_metadata(item)
            except (KeyError, ValueError, TypeError, OverflowError, AttributeError, OSError):
                continue
            if image["camera"] and contains(ring, image["camera"]):
                images[image["id"]] = image
    return {"images": sorted(images.values(), key=lambda x: x["capture_at"] or "", reverse=True),
            "limited": limited, "limit": limit}


def mapillary_image(token, ident):
    if not re.fullmatch(r"[0-9]{1,32}", ident):
        raise ValueError("Некорректный идентификатор снимка.")
    raw = request_json("Mapillary", f"{GRAPH}/{ident}",
                       {"fields": MAPILLARY_FIELDS + ",thumb_1024_url"}, token=token)
    data = mapillary_metadata(raw)
    thumbnail = raw.get("thumb_1024_url")
    if isinstance(thumbnail, str) and urlparse(thumbnail).scheme == "https":
        data["thumbnail"] = thumbnail
    return data
