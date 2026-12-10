import io
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.app.api import API
from backend.app.area_analysis import discover_images, tile_images, tile_lonlat, tile_plan, tile_xy
from backend.app.geo import circle, distance
from backend.app.jobs import TERMINAL
from backend.app.model_config import model_record
from backend.app.providers import MapillaryError, ProviderError, road_network
from backend.app.results import observed_meters


class TerritoryTests(unittest.TestCase):
    def test_road_provider_retries_an_outage_but_respects_rate_limit(self):
        ring = circle((40.4, 56.13), 100)
        with patch("backend.app.providers.request_json", side_effect=[
            ProviderError("DNS", 503), {"elements": []}
        ]) as request:
            self.assertEqual(road_network(ring), [])
            self.assertEqual(request.call_count, 2)
            self.assertIn("out geom", request.call_args.args[2]["data"])
        with patch("backend.app.providers.request_json", side_effect=ProviderError("rate limit", 429)) as request:
            with self.assertRaisesRegex(ProviderError, "rate limit"):
                road_network(ring)
            self.assertEqual(request.call_count, 1)

    def test_large_region_deduplicates_ids_without_bbox_pagination(self):
        ring = circle((40.4, 56.13), 20_000)
        plan, limited = tile_plan(ring)
        self.assertTrue(limited)
        self.assertLessEqual(len(plan), 64)
        self.assertEqual(len(plan), len(set(plan)))
        image = {"id": "123", "capture_at": "2026-09-01"}
        with patch("backend.app.area_analysis.tile_images", return_value=[image]) as tiles:
            result = discover_images("test", ring)
        self.assertEqual(tiles.call_count, len(plan))
        self.assertEqual(result["images"], [image])

    def test_small_network_falls_back_to_osm_map(self):
        ring = circle((40.4, 56.13), 100)
        xml = b'<osm><node id="1" lon="40.399" lat="56.13"/><node id="2" lon="40.401" lat="56.13"/>' \
              b'<way id="3"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/></way></osm>'
        with patch("backend.app.providers.request_json", side_effect=ProviderError("timeout", 503)), \
                patch("backend.app.providers.urlopen", return_value=io.BytesIO(xml)) as osm:
            roads = road_network(ring)
        self.assertEqual(roads[0]["osm_way_id"], "3")
        self.assertIn("api.openstreetmap.org/api/0.6/map?bbox=", osm.call_args.args[0].full_url)

    @patch("backend.app.area_analysis.time.sleep")
    def test_discovery_falls_back_to_tiles_and_preserves_partial_results(self, _sleep):
        ring = circle((40.4, 56.13), 100)
        timeout = MapillaryError("network", "Mapillary timed out", 503)
        image = {"id": "123", "capture_at": "2026-09-01"}
        with patch("backend.app.area_analysis.mapillary_list", side_effect=timeout), \
                patch("backend.app.area_analysis.tile_plan", return_value=([(1, 1), (1, 2)], False)), \
                patch("backend.app.area_analysis.tile_images", side_effect=[timeout, timeout, [image]]) as tiles:
            result = discover_images("test", ring)
        self.assertEqual(tiles.call_count, 3)
        self.assertEqual(result["images"], [image])
        self.assertTrue(result["limited"])

    def test_decodes_image_tile(self):
        try:
            import mapbox_vector_tile
        except ImportError:
            self.skipTest("install mapbox-vector-tile to exercise the decoder")
        lon, lat = 40.4, 56.13
        x, y = (int(value) for value in tile_xy(lon, lat))
        camera = tile_lonlat(x + 0.5, y + 0.5)
        pbf = mapbox_vector_tile.encode({"name": "image", "features": [
            {"geometry": "POINT (2048 2048)", "properties": {"id": 123, "captured_at": 1770000000000}}
        ]})
        with patch("backend.app.area_analysis.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(pbf)
            found = tile_images("test", x, y, circle(camera, 100))
        self.assertEqual(found[0]["id"], "123")
        self.assertLess(distance(found[0]["camera"], camera), 1)

    def test_coverage_uses_union_of_observed_sections(self):
        self.assertEqual(observed_meters([10, 30, 180], 200), 100)

    def test_territory_worker_persists_results_and_cancel(self):
        area_body = {"name": "CI", "kind": "radius", "center": [40.4, 56.13], "radius": 100}
        points = [[40.399, 56.13], [40.401, 56.13]]
        road = {"id": "road-test", "osm_way_id": "123", "name": "CI", "highway_type": "residential",
                "coordinates": points, "length_m": distance(*points)}
        frame = {"id": "123", "camera": [40.4, 56.13], "heading": 90, "capture_at": "2026-09-01T00:00:00+00:00"}
        detector = SimpleNamespace(record=model_record, cv2=SimpleNamespace(COLOR_RGB2BGR=0,
            cvtColor=lambda pixels, _: pixels, imencode=lambda *_: (False, None)),
            predict=lambda _: [{"class_name": "Pothole", "confidence": 0.9, "bbox": [10, 10, 30, 30]}])
        prepared = SimpleNamespace(pixels=None, width=100, height=100, quality=1, rejection=None)

        def terminal(api, ident):
            for _ in range(200):
                run = api.run(ident)
                if run["status"] in TERMINAL and api.jobs.running is None:
                    return run
                time.sleep(.01)
            self.fail("worker did not finish")

        with tempfile.TemporaryDirectory() as tmp, patch("backend.app.api.road_network", return_value=[road]), \
                patch("backend.app.api.TokenStore.read", return_value="MLY|test-token"), \
                patch("backend.app.jobs.discover_images", return_value={"images": [frame], "limited": False}) as discover, \
                patch("backend.app.jobs.download_frame", return_value=(b"image", {"sequence": "s", "source": "mapillary"})) as download, \
                patch("backend.app.jobs.prepare_image", return_value=prepared):
            api = API(Path(tmp))
            api.jobs.detector = detector
            area = api.dispatch("POST", ["areas"], {}, area_body)
            route = {"area_id": area["id"]}
            first = api.dispatch("POST", ["analyses", "territory"], {}, route)
            run = terminal(api, first["id"])
            self.assertEqual(run["status"], "COMPLETED", run["error_message"])
            report = api.dispatch("GET", ["analyses", run["id"], "summary"], {}, {})
            self.assertEqual(report["pothole_count"], 1)
            self.assertAlmostEqual(report["observed_length_m"], 50)
            self.assertEqual(report["capture_dates"], ["2026-09-01"])
            self.assertEqual(report["images"][0]["road_segment_id"], "road-test")
            self.assertEqual(report["damage_index"], 20)
            selected = {**frame, "road_id": "road-test", "position_m": 50, "location_confidence": 1}
            download.side_effect = [MapillaryError("network", "Mapillary timed out", 503), download.return_value]
            with patch("backend.app.jobs.select_frames", return_value=([selected, {**selected, "id": "124"}], False)):
                fallback = api.dispatch("POST", ["analyses", "territory"], {}, route)
                fallback_run = terminal(api, fallback["id"])
            self.assertEqual(fallback_run["status"], "COMPLETED")
            self.assertEqual(fallback_run["failed_images"], 1)
            self.assertEqual(fallback_run["processed_images"], 2)
            self.assertEqual(fallback_run["coverage_limited"], 1)
            entered = threading.Event()

            def cancellable(_token, _ring, cancel, _progress):
                entered.set()
                cancel.wait(3)
                return {"images": [frame], "limited": False}

            discover.side_effect = cancellable
            second = api.dispatch("POST", ["analyses", "territory"], {}, route)
            self.assertTrue(entered.wait(3))
            self.assertEqual(api.run(second["id"])["status"], "DISCOVERING")
            self.assertTrue(api.jobs.cancel(second["id"]))
            self.assertEqual(terminal(api, second["id"])["status"], "CANCELLED")
