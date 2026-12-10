from __future__ import annotations

import json
import logging
import math
import os
import re
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from xml.etree import ElementTree

from .geo import bounds, contains, parse_roads, point

USER_AGENT = "RoadScope/0.1 (interactive Windows GIS; OpenStreetMap data)"
GEOCODER = os.environ.get("ROADSCOPE_GEOCODER", "https://nominatim.openstreetmap.org/search")
OVERPASS = os.environ.get("ROADSCOPE_OVERPASS", "https://overpass-api.de/api/interpreter")
OVERPASS_FALLBACK = "https://overpass.private.coffee/api/interpreter"
OSM_MAP = "https://api.openstreetmap.org/api/0.6/map"
GRAPH = "https://graph.mapillary.com"
MAPILLARY_PROBE = {"fields": "id", "limit": 1, "bbox": "40.3970,56.1260,40.3980,56.1270"}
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


class MapillaryError(ProviderError):
    def __init__(self, state, message, status=502):
        super().__init__(message, status)
        self.state = state


def mapillary_http_error(exc, token):
    try:
        error = json.loads(exc.read(8192)).get("error", {})
        code = error.get("code")
        message = error.get("message")
    except (ValueError, OSError, AttributeError, TypeError):
        code, message = None, None
    if isinstance(message, str):
        for secret in [token, *(part for part in token.split("|") if len(part) >= 8)]:
            message = message.replace(secret, "[скрыто]")
        message = re.sub(r"(?i)https?://\S+|(?:OAuth|Bearer)\s+\S+|MLY(?:\||%7c)\S+", "[скрыто]", message)
        message = " ".join(message.split())[:240]
    else:
        message = "Сообщение API отсутствует"
    status = exc.code
    logging.getLogger("roadscope.mapillary").warning(
        "Graph API HTTP %d code=%s message=%s", status, code if type(code) is int else "-", message)
    if status == 401 or code == 190:
        return MapillaryError("invalid", "Неверный токен Mapillary. Проверьте его или замените.", 401)
    if status == 403 or code in (10, 200):
        return MapillaryError("forbidden", "Нет доступа к API Mapillary для этого токена.", 403)
    if status == 429 or code in (4, 17, 32, 613):
        return MapillaryError("limited", "Mapillary ограничил запросы. Повторите позже.", 429)
    if status == 400:
        return MapillaryError("bad_request", "Mapillary отклонил параметры запроса (HTTP 400).", 400)
    return MapillaryError("unavailable", f"API Mapillary временно недоступен (HTTP {status}).")


def mapillary_network_error(exc, host="graph.mapillary.com"):
    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, ssl.SSLError):
        detail = "Ошибка TLS. Проверьте системные сертификаты и дату Windows."
    elif isinstance(reason, socket.gaierror):
        detail = f"Не удалось разрешить адрес {host} (DNS)."
    elif isinstance(reason, TimeoutError):
        detail = f"Время ожидания ответа Mapillary истекло ({host})."
    else:
        detail = f"Не удалось подключиться к {host}. Проверьте сеть и прокси."
    logging.getLogger("roadscope.mapillary").warning("Mapillary network: %s", detail)
    return MapillaryError("network", detail, 503)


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
                result = json.loads(response.read(24_000_000))
                if token:
                    logging.getLogger("roadscope.mapillary").info("Graph API HTTP %d", response.status)
                return result
        except HTTPError as exc:
            try:
                if token:
                    failure = mapillary_http_error(exc, token)
                    if exc.code < 500 or attempt or failure.state != "unavailable":
                        raise failure from None
                elif exc.code == 429:
                    raise ProviderError(f"{service} ограничил запросы. Повторите позже.", 429) from None
                else:
                    raise ProviderError(f"{service} ответил с ошибкой HTTP {exc.code}.", exc.code) from None
            finally:
                exc.close()
        except (URLError, OSError) as exc:
            if token:
                failure = mapillary_network_error(exc, urlparse(url).hostname)
                reason = exc.reason if isinstance(exc, URLError) else exc
                if attempt or not isinstance(reason, (TimeoutError, ConnectionError)):
                    raise failure from None
            else:
                reason = exc.reason if isinstance(exc, URLError) else exc
                host = urlparse(url).hostname
                for kind, detail in ((socket.gaierror, "ошибка DNS"), (ssl.SSLError, "ошибка TLS"),
                                     (TimeoutError, "истекло время ожидания")):
                    if isinstance(reason, kind):
                        raise ProviderError(f"{service} ({host}): {detail}.", 503) from None
                raise ProviderError(f"{service} недоступен. Проверьте интернет и повторите запрос.", 503) from None
        except (ValueError, UnicodeError):
            if token:
                raise MapillaryError("unavailable", "Mapillary вернул некорректный ответ.") from None
            raise ProviderError(f"{service} вернул некорректный ответ.") from None
        time.sleep(1)
    raise ProviderError(f"{service} недоступен.")


def mapillary_probe(token):
    result = request_json("Mapillary", GRAPH + "/images", MAPILLARY_PROBE, token=token)
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise MapillaryError("unavailable", "Mapillary не вернул список снимков.")
    return len(result["data"])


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
    failures = []
    endpoints = (OVERPASS,) if "ROADSCOPE_OVERPASS" in os.environ else (OVERPASS, OVERPASS_FALLBACK)
    for endpoint in endpoints:
        host = urlparse(endpoint).hostname
        try:
            result = request_json("Overpass", endpoint, {"data": query}, timeout=30)
            return parse_road_export(result, ring)
        except ValueError as exc:
            failures.append(f"{host}: {exc}")
        except ProviderError as exc:
            if exc.status in (400, 401, 403, 429):
                raise ProviderError(f"{host}: {exc}", exc.status) from None
            failures.append(f"{host}: {exc}")
    # The editing API is reserved for a single small fallback request; large
    # extracts and frequent read traffic belong on Overpass.
    if "ROADSCOPE_OVERPASS" not in os.environ and (east - west) * (north - south) <= 0.001:
        try:
            return osm_map_roads(ring)
        except ProviderError as exc:
            failures.append(f"api.openstreetmap.org: {exc}")
    raise ProviderError("Дорожная сеть OpenStreetMap недоступна. " + " ".join(failures), 503)


def osm_map_roads(ring):
    bbox = ",".join(f"{value:.7f}" for value in bounds(ring))
    request = Request(f"{OSM_MAP}?bbox={bbox}", headers={"User-Agent": USER_AGENT, "Accept": "application/xml"})
    try:
        with urlopen(request, timeout=15) as response:
            raw = response.read(OSM_IMPORT_LIMIT + 1)
    except HTTPError as exc:
        with exc:
            raise ProviderError(f"OSM API ответил HTTP {exc.code}.", exc.code) from None
    except (URLError, OSError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        detail = "ошибка DNS" if isinstance(reason, socket.gaierror) else "ошибка TLS" if isinstance(reason, ssl.SSLError) else "нет ответа или соединения"
        raise ProviderError(f"OSM API: {detail}.", 503) from None
    if len(raw) > OSM_IMPORT_LIMIT:
        raise ProviderError("Ответ OSM API слишком велик. Уменьшите территорию.")
    try:
        root = ElementTree.fromstring(raw)
        if root.tag != "osm":
            raise ValueError
        nodes = {node.attrib["id"]: {"lon": float(node.attrib["lon"]), "lat": float(node.attrib["lat"])}
                 for node in root.findall("node")}
        ways = []
        for way in root.findall("way"):
            tags = {tag.attrib["k"]: tag.attrib["v"] for tag in way.findall("tag")}
            if tags.get("highway") in OSM_ROAD_TYPES:
                ways.append({"type": "way", "id": int(way.attrib["id"]), "tags": tags,
                             "geometry": [nodes[nd.attrib["ref"]] for nd in way.findall("nd")]})
        return parse_road_export({"elements": ways}, ring)
    except (ElementTree.ParseError, KeyError, ValueError):
        raise ProviderError("OSM API вернул неполную или некорректную геометрию.") from None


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


def mapillary_list(token, ring, limit=2000, start=None, end=None):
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
            raise MapillaryError("unavailable", "Mapillary не вернул список снимков.")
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
