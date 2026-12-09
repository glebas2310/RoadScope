from __future__ import annotations

import hashlib
import json
import math
from typing import Iterable

Point = tuple[float, float]
EARTH = 6_371_008.8


def point(value) -> Point:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("Укажите долготу и широту.")
    x, y = (float(v) for v in value)
    if not (-180 <= x <= 180 and -85 <= y <= 85):
        raise ValueError("Координаты за пределами карты.")
    return x, y


def cross(first, second):
    return first[0] * second[1] - first[1] * second[0]


def offset(a, b):
    return a[0] - b[0], a[1] - b[1]


def intersections(a, b, c, d):
    direction, edge = offset(b, a), offset(d, c)
    delta = offset(c, a)
    divisor = cross(direction, edge)
    if abs(divisor) < 1e-14:
        if abs(cross(delta, direction)) > 1e-14 or not any(direction):
            return []
        axis = int(abs(direction[1]) > abs(direction[0]))
        start, end = sorted((p[axis] - a[axis]) / direction[axis] for p in (c, d))
        return [max(0.0, start), min(1.0, end)] if start <= 1 and end >= 0 else []
    t, u = cross(delta, edge) / divisor, cross(delta, direction) / divisor
    return [min(1.0, max(0.0, t))] if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9 else []


def contains(ring, position):
    x, y = position
    inside = False
    for a, b in zip(ring, ring[1:]):
        if abs(cross(offset(b, a), offset(position, a))) < 1e-12 and all(
            min(a[i], b[i]) - 1e-9 <= position[i] <= max(a[i], b[i]) + 1e-9 for i in (0, 1)
        ):
            return True
        if (a[1] > y) != (b[1] > y):
            cut = (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]
            if x < cut:
                inside = not inside
    return inside


def bounds(points: Iterable[Point]):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def distance(a, b):
    lat1, lat2 = math.radians(a[1]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, math.radians(b[0] - a[0])
    h = math.sin(dlat / 2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2)**2
    return 2 * EARTH * math.asin(min(1, math.sqrt(h)))


def circle(center, radius):
    lng, lat = map(math.radians, center)
    step = radius / EARTH
    result = []
    for i in range(64):
        angle = 2 * math.pi * i / 64
        y = math.asin(math.sin(lat) * math.cos(step) + math.cos(lat) * math.sin(step) * math.cos(angle))
        x = lng + math.atan2(math.sin(angle) * math.sin(step) * math.cos(lat),
                             math.cos(step) - math.sin(lat) * math.sin(y))
        result.append(point([math.degrees(x), math.degrees(y)]))
    return result + result[:1]


def area_geometry(body):
    kind = body.get("kind")
    if kind == "radius":
        radius = float(body.get("radius", 0))
        if not 50 <= radius <= 20_000:
            raise ValueError("Радиус должен быть от 50 до 20 000 м.")
        ring = circle(point(body.get("center")), radius)
    elif kind == "polygon":
        vertices = body.get("vertices")
        if not isinstance(vertices, list) or not 3 <= len(vertices) <= 120:
            raise ValueError("Полигону нужны от 3 до 120 вершин.")
        ring = [point(v) for v in vertices]
        if ring[0] == ring[-1]:
            ring.pop()
        if len(set(ring)) != len(ring) or len(ring) < 3:
            raise ValueError("Уберите повторяющиеся вершины полигона.")
        ring.append(ring[0])
        edges = list(zip(ring, ring[1:]))
        for i, (a, b) in enumerate(edges):
            for j in range(i + 2, len(edges) - int(i == 0)):
                if intersections(a, b, *edges[j]):
                    raise ValueError("Граница полигона пересекает сама себя.")
    else:
        raise ValueError("Выберите радиус или полигон.")
    west, south, east, north = bounds(ring)
    if distance((west, south), (east, north)) > 60_000 or east - west > 15:
        raise ValueError("Выберите территорию с диагональю до 60 км.")
    origin = ring[0]
    if abs(sum(cross(offset(a, origin), offset(b, origin)) for a, b in zip(ring, ring[1:]))) < 1e-11:
        raise ValueError("Площадь территории слишком мала.")
    return {"type": "Polygon", "coordinates": [ring]}


def clip_line(line, ring):
    """Return contiguous portions inside the polygon, including boundary edges."""
    pieces = []
    current = None
    for a, b in zip(line, line[1:]):
        if a == b:
            continue
        delta = offset(b, a)
        cuts = {0.0, 1.0}
        for c, d in zip(ring, ring[1:]):
            cuts.update(intersections(a, b, c, d))
        ordered = sorted(cuts)
        for start, end in zip(ordered, ordered[1:]):
            if end - start < 1e-10:
                continue
            def at(t):
                return a if t == 0 else b if t == 1 else (a[0] + t * delta[0], a[1] + t * delta[1])

            if contains(ring, at((start + end) / 2)):
                left, right = at(start), at(end)
                if current is not None and current[-1] == left:
                    current.append(right)
                else:
                    current = [left, right]
                    pieces.append(current)
            else:
                current = None
    return pieces


def parse_roads(elements, ring):
    roads = []
    for item in elements:
        if item.get("type") != "way":
            continue
        tags = item.get("tags") or {}
        line = [point([p["lon"], p["lat"]]) for p in item.get("geometry", []) if p]
        for path in clip_line(line, ring):
            meters = sum(distance(a, b) for a, b in zip(path, path[1:]))
            if meters < 1:
                continue
            digest = hashlib.sha256(json.dumps(path).encode()).hexdigest()[:20]
            roads.append({"id": f'{item["id"]}-{digest}', "osm_way_id": str(item["id"]),
                          "name": tags.get("name", "Без названия"), "highway_type": tags.get("highway"),
                          "coordinates": path, "length_m": meters})
    return roads


def match_road(camera, heading, roads):
    if camera is None:
        return None, None
    longitude, latitude = camera
    xscale = math.pi * EARTH / 180 * math.cos(math.radians(latitude))
    yscale = math.pi * EARTH / 180
    ranked = []
    for road in roads:
        coords = road["coordinates"]
        best = None
        for a, b in zip(coords, coords[1:]):
            x, y = (a[0] - longitude) * xscale, (a[1] - latitude) * yscale
            dx, dy = (b[0] - a[0]) * xscale, (b[1] - a[1]) * yscale
            square = dx * dx + dy * dy
            if square == 0:
                continue
            t = min(1.0, max(0.0, -(x * dx + y * dy) / square))
            gap = math.hypot(x + t * dx, y + t * dy)
            if gap > 25:
                continue
            direction = math.degrees(math.atan2(dx, dy))
            error = None if heading is None else abs((direction - heading + 90) % 180 - 90)
            if error is not None and error > 45:
                continue
            rank = gap + (0 if error is None else 0.3 * error)
            weight = max(0.0, 1.0 - gap / 35) * (0.77 if error is None else 1 - error / 90)
            if best is None or rank < best[0]:
                best = rank, weight
        if best is not None:
            ranked.append((*best, road["id"]))
    ranked.sort()
    if not ranked or ranked[0][1] < 0.50:
        return None, None
    if len(ranked) > 1 and ranked[1][0] - ranked[0][0] < 6:
        return None, None
    return ranked[0][2], round(ranked[0][1], 3)
