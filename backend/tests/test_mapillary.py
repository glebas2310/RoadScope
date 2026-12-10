import io
import json
import os
import socket
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from backend.app.providers import MapillaryError, mapillary_probe
from backend.app.server import Server
from backend.tests.http_transport import request


TOKEN = "MLY|123456789|test-token-bytes"
VALIDATE = "/api/v1/integrations/mapillary/validate"
RECHECK = "/api/v1/integrations/mapillary/recheck"
STATUS = "/api/v1/system/status"


class Response(io.BytesIO):
    status = 200


class MapillaryTests(unittest.TestCase):
    @patch("backend.app.providers.build_opener")
    def test_probe_sends_exact_query_and_oauth_header_and_accepts_empty_data(self, build):
        build.return_value.open.return_value = Response(b'{"data":[]}')
        self.assertEqual(mapillary_probe(TOKEN), 0)
        req = build.return_value.open.call_args.args[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(req.get_header("Authorization"), "OAuth " + TOKEN)
        url = urlsplit(req.full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "graph.mapillary.com", "/images"))
        self.assertEqual(parse_qs(url.query), {
            "fields": ["id"], "limit": ["1"], "bbox": ["40.3970,56.1260,40.3980,56.1270"],
        })

    @patch("backend.app.providers.time.sleep")
    @patch("backend.app.providers.build_opener")
    def test_http_failures_are_distinct_and_logs_redact_token(self, build, _):
        for status, code, state in [(401, 190, "invalid"), (403, 10, "forbidden"),
                                    (400, 190, "invalid"), (400, 100, "bad_request"),
                                    (429, 4, "limited"), (503, 2, "unavailable")]:
            with self.subTest(status=status, code=code):
                def fail(req, **kwargs):
                    body = json.dumps({"error": {"message": f"Upstream echoed OAuth {TOKEN}", "code": code}})
                    raise HTTPError(req.full_url, status, "failed", {}, io.BytesIO(body.encode()))
                build.return_value.open.side_effect = fail
                with self.assertLogs("roadscope.mapillary") as logs, self.assertRaises(MapillaryError) as err:
                    mapillary_probe(TOKEN)
                self.assertEqual(err.exception.state, state)
                self.assertIn(f"HTTP {status}", " ".join(logs.output))
                self.assertNotIn(TOKEN, " ".join(logs.output))
                self.assertNotIn("test-token-bytes", " ".join(logs.output))

    @patch("backend.app.providers.build_opener")
    @patch("backend.app.providers.time.sleep")
    def test_graph_retries_timeout_once(self, sleep, build):
        response = io.BytesIO(b'{"data": []}')
        response.status = 200
        build.return_value.open.side_effect = [URLError(TimeoutError()), response]
        self.assertEqual(mapillary_probe(TOKEN), 0)
        self.assertEqual(build.return_value.open.call_count, 2)
        sleep.assert_called_once()

    @patch("backend.app.providers.build_opener")
    def test_network_diagnostics(self, build):
        for reason, detail in [(socket.gaierror(), "DNS"), (ssl.SSLError(), "TLS"), (TimeoutError(), "Время")]:
            with self.subTest(detail=detail), self.assertLogs("roadscope.mapillary"):
                build.return_value.open.side_effect = URLError(reason)
                with self.assertRaisesRegex(MapillaryError, detail) as err:
                    mapillary_probe(TOKEN)
                self.assertEqual(err.exception.state, "network")

    @unittest.skipUnless(os.name == "nt", "requires Windows DPAPI")
    @patch("backend.app.api.mapillary_probe")
    def test_local_http_validation_dpapi_restart_recheck_and_failed_replacement(self, probe):
        def http(server, target, method="GET", body=None):
            headers = {"Authorization": f"Bearer {server.token}"}
            status, _, payload = request(server, method, target, headers, json.dumps(body).encode() if body else b"")
            self.assertNotIn(TOKEN.encode(), payload)
            return status, json.loads(payload)

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            with Server(path, None) as server:
                self.assertEqual(http(server, STATUS)[1]["mapillary"]["state"], "missing")
                self.assertEqual(http(server, RECHECK, "POST")[0], 409)
                self.assertEqual(http(server, VALIDATE, "POST", {"token": "OAuth " + TOKEN})[0], 422)
                def check(candidate):
                    self.assertEqual(candidate, TOKEN)
                    self.assertEqual(http(server, STATUS)[1]["mapillary"]["state"], "checking")
                    return 0
                probe.side_effect = check
                result = http(server, VALIDATE, "POST", {"token": "  " + TOKEN + " "})
                self.assertEqual(result, (200, {"configured": True, "validated": True, "image_count": 0}))
                self.assertEqual(http(server, STATUS)[1]["mapillary"]["state"], "connected")
                self.assertNotIn(TOKEN.encode(), (path / "mapillary.secret").read_bytes())
            with Server(path, None) as restarted:
                self.assertEqual(http(restarted, STATUS)[1]["mapillary"], {"configured": True, "state": "saved"})
                probe.side_effect = None
                probe.return_value = 1
                self.assertEqual(http(restarted, RECHECK, "POST")[0], 200)
                probe.assert_called_with(TOKEN)
                probe.side_effect = MapillaryError("invalid", "Неверный токен", 401)
                self.assertEqual(http(restarted, VALIDATE, "POST", {"token": TOKEN + "bad"})[0], 401)
                self.assertEqual(restarted.api.tokens.read(), TOKEN)
                probe.side_effect = MapillaryError("network", "Ошибка сети", 503)
                self.assertEqual(http(restarted, RECHECK, "POST")[0], 503)
                self.assertEqual(http(restarted, STATUS)[1]["mapillary"]["state"], "network")
                self.assertEqual(http(restarted, "/api/v1/integrations/mapillary/token", "DELETE")[0], 200)
                self.assertEqual(http(restarted, STATUS)[1]["mapillary"]["state"], "missing")
