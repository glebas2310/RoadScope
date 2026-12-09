import tempfile
import unittest
import json
from pathlib import Path
from unittest.mock import patch

from backend.app.geo import area_geometry, clip_line, match_road, parse_roads
from backend.app.database import now
from backend.app.providers import mapillary_list, mapillary_metadata
from backend.app.server import DEFAULT_UI, DESKTOP_ORIGIN, Server
from backend.app.settings import TokenStore
from backend.tests.http_transport import request


class GeometryTests(unittest.TestCase):
    def test_concave_polygon_clips_line_into_separate_parts(self):
        shape = [(0, 0), (.03, 0), (.03, .03), (.02, .03),
                 (.02, .01), (.01, .01), (.01, .03), (0, .03), (0, 0)]
        line = [(-.01, .02), (.04, .02)]
        pieces = clip_line(line, shape)
        self.assertEqual(len(pieces), 2)
        self.assertAlmostEqual(pieces[0][1][0], .01)
        self.assertAlmostEqual(pieces[1][0][0], .02)

    def test_crossed_polygon_rejected(self):
        with self.assertRaisesRegex(ValueError, "пересекает"):
            area_geometry({"kind": "polygon", "vertices": [(0, 0), (.01, .01), (.01, 0), (0, .01)]})

    def test_osm_length_uses_dead_reckoning_of_clipped_part(self):
        ring = [(40, 56), (40.01, 56), (40.01, 56.01), (40, 56.01), (40, 56)]
        element = {"type": "way", "id": 123, "tags": {"highway": "residential"},
                   "geometry": [{"lon": 39.99, "lat": 56.005}, {"lon": 40.02, "lat": 56.005}]}
        road, = parse_roads([element], ring)
        self.assertAlmostEqual(road["length_m"], 621.7, delta=2)
        self.assertAlmostEqual(road["coordinates"][0][0], 40.0)
        self.assertAlmostEqual(road["coordinates"][-1][0], 40.01)

    def test_ambiguous_road_matches_are_excluded(self):
        east = {"id": "east", "coordinates": [[40, 56], [40.001, 56]]}
        nearby = {"id": "nearby", "coordinates": [[40, 56.00002], [40.001, 56.00002]]}
        camera = [40.0005, 56.00001]
        self.assertEqual(match_road(camera, 90, [east])[0], "east")
        self.assertEqual(match_road(camera, 90, [east, nearby]), (None, None))
        self.assertEqual(match_road(camera, 0, [east]), (None, None))

    def test_mapillary_metadata_uses_computed_camera_and_durable_id(self):
        item = mapillary_metadata({"id": "123", "computed_geometry": {"coordinates": [40, 56]},
                                   "geometry": {"coordinates": [40.1, 56]}, "captured_at": 1600000000000,
                                   "creator": {"username": "photographer"},
                                   "thumb_1024_url": "https://example.test/temporary"})
        self.assertEqual(item["camera"], (40, 56))
        self.assertEqual(item["creator"], "photographer")
        self.assertFalse("thumbnail" in item)
        self.assertTrue(item["source_url"].endswith("pKey=123"))

    def test_mapillary_large_search_enforces_request_and_image_budget(self):
        ring = [(40, 56), (40.2, 56), (40.2, 56.1), (40, 56.1), (40, 56)]
        image = {"id": "132", "geometry": {"coordinates": [40.1, 56.05]}}
        with patch("backend.app.providers.request_json", return_value={"data": [image]}) as fetch:
            result = mapillary_list("test", ring, limit=6, start="2026-01-01")
        self.assertEqual([item["id"] for item in result["images"]], ["132"])
        self.assertEqual(fetch.call_count, 3)
        args = [call.args[2] for call in fetch.call_args_list]
        self.assertEqual(sum(query["limit"] for query in args), 6)
        for query in args:
            west, south, east, north = map(float, query["bbox"].split(","))
            self.assertLess((east - west) * (north - south), .01)
            self.assertEqual(query["start_captured_at"], "2026-01-01T00:00:00Z")


class RuntimeTests(unittest.TestCase):
    def test_overpass_import_stores_roads_and_preserves_them_after_rejected_import(self):
        with tempfile.TemporaryDirectory() as temp, Server(Path(temp), DEFAULT_UI) as server:
            api = server.api
            area = api.dispatch("POST", ["areas"], {}, {
                "kind": "radius", "center": [40.4, 56.13], "radius": 500,
            })
            target = f"/api/v1/areas/{area['id']}/roads/import"
            auth = {"Authorization": f"Bearer {server.token}", "Content-Type": "application/octet-stream"}
            element = {"type": "way", "id": 100, "tags": {"highway": "residential"},
                       "geometry": [{"lon": 40.39, "lat": 56.13}, {"lon": 40.41, "lat": 56.13}]}
            status, _, _ = request(server, "POST", target, auth, json.dumps({"elements": [element]}).encode())
            self.assertEqual(status, 200)
            roads = api.db.roads(area["id"])
            self.assertEqual(roads[0]["osm_way_id"], "100")
            self.assertAlmostEqual(roads[0]["length_m"], 1000, delta=10)
            status, _, _ = request(server, "POST", target, auth, b'{"elements":[]}')
            self.assertEqual(status, 422)
            self.assertEqual(api.db.roads(area["id"]), roads)

    def test_loopback_requires_per_launch_token_and_same_origin(self):
        with tempfile.TemporaryDirectory() as temp, Server(Path(temp), DEFAULT_UI) as server:
            route = "/api/v1/health"
            self.assertEqual(request(server, "GET", route)[0], 401)
            headers = {"Authorization": f"Bearer {server.token}"}
            status, _, payload = request(server, "GET", route, headers)
            self.assertEqual((status, payload), (200, b'{"status":"ok"}'))
            self.assertEqual(request(server, "GET", route, {**headers, "Origin": "https://example.test"})[0], 401)

    def test_desktop_sidecar_serves_authenticated_api_to_tauri(self):
        with tempfile.TemporaryDirectory() as temp, Server(Path(temp), None) as server:
            route = "/api/v1/health"
            origin = {"Origin": DESKTOP_ORIGIN}
            status, headers, _ = request(server, "OPTIONS", route, origin)
            self.assertEqual(status, 204)
            self.assertEqual(headers["Access-Control-Allow-Origin"], DESKTOP_ORIGIN)
            self.assertEqual(request(server, "GET", route, origin)[0], 401)
            auth = {"Authorization": f"Bearer {server.token}"}
            status, headers, payload = request(server, "GET", route, {**auth, **origin})
            self.assertEqual((status, payload), (200, b'{"status":"ok"}'))
            self.assertEqual(headers["Access-Control-Allow-Origin"], DESKTOP_ORIGIN)
            status, headers, _ = request(server, "GET", route, {**auth, "Origin": "https://example.test"})
            self.assertEqual(status, 401)
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.assertEqual(request(server, "GET", "/index.html")[0], 404)

    def test_saved_area_survives_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            with Server(Path(temp), DEFAULT_UI) as server:
                area = server.api.dispatch("POST", ["areas"], {}, {
                    "kind": "radius", "center": [40.4, 56.13], "radius": 500, "name": "Владимир",
                })
            with Server(Path(temp), DEFAULT_UI) as restarted:
                saved = restarted.api.dispatch("GET", ["areas"], {}, {})
                self.assertEqual(saved[0]["id"], area["id"])
                self.assertEqual(saved[0]["name"], "Владимир")
                with restarted.api.db.connect() as conn:
                    self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                    self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_spatial_index_only_checks_segments_in_analysis_snapshot(self):
        with tempfile.TemporaryDirectory() as temp, Server(Path(temp), DEFAULT_UI) as server:
            database = server.api.db
            area = server.api.dispatch("POST", ["areas"], {}, {
                "kind": "radius", "center": [40.4, 56.13], "radius": 500,
            })
            near = {"id": "near", "osm_way_id": "123", "name": "Улица", "highway_type": "residential",
                    "coordinates": [(40.3995, 56.13), (40.4005, 56.13)], "length_m": 62}
            far = {**near, "id": "far", "coordinates": [(40.401, 56.131), (40.402, 56.131)]}
            database.save_roads(area["id"], [near, far])
            with database.connect() as conn:
                conn.execute("INSERT INTO model_registry VALUES ('m','model','weights','hash','pt','[]','{}',?,1)", (now(),))
                conn.execute("""INSERT INTO analysis_runs
                    (id,area_id,model_id,model_snapshot,status,started_at,total_images)
                    VALUES ('r',?,'m','{}','COMPLETED',?,1)""", (area["id"], now()))
                conn.executemany("INSERT INTO analysis_segments VALUES ('r',?)", [("near",), ("far",)])
            self.assertEqual([r["id"] for r in database.nearby_roads("r", (40.4, 56.13))], ["near"])
            self.assertEqual(database.nearby_roads("other", (40.4, 56.13)), [])

    @unittest.skipUnless(__import__("os").name == "nt", "Windows DPAPI")
    def test_dpapi_token_is_not_saved_as_plain_text(self):
        with tempfile.TemporaryDirectory() as temp:
            store = TokenStore(Path(temp))
            store.save("test-secret-for-dpapi")
            self.assertNotIn(b"test-secret-for-dpapi", store.file.read_bytes())
            self.assertEqual(store.read(), "test-secret-for-dpapi")
            store.delete()
            self.assertEqual(store.read(), "")
