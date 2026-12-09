import assert from "node:assert/strict";
import test from "node:test";
import { project, radiusRing, unproject } from "../ui/map.js";

test("Web Mercator preserves coordinates after a round trip", () => {
  const point = [40.4066, 56.1291];
  const restored = unproject(project(point, 13), 13);
  assert.ok(restored.every((coordinate, index) => Math.abs(coordinate - point[index]) < 1e-10));
});

test("a circle with a 1 km radius has a closed ring and the expected north edge", () => {
  const center = [40.4066, 56.1291];
  const result = radiusRing(center, 1000);
  assert.equal(result.length, 65);
  assert.ok(Math.abs(result[0][1] - center[1] - .0089932) < 1e-7);
  assert.ok(Math.abs(result[0][1] - result.at(-1)[1]) < 1e-12);
});
