from __future__ import annotations

import argparse
import hmac
import json
import logging
import mimetypes
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .api import API
from .database import encode
from .jobs import IMAGE_LIMIT, TERMINAL
from .providers import OSM_IMPORT_LIMIT, ProviderError

DEFAULT_UI = Path(__file__).resolve().parents[2] / "desktop" / "ui"
PREFIX = "/api/v1/"
DESKTOP_ORIGIN = "http://tauri.localhost"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
       "img-src 'self' https: blob: data:; connect-src 'self' https:; "
       "frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")


class Server(ThreadingHTTPServer):
    def __init__(self, directory, frontend):
        super().__init__(("127.0.0.1", 0), Handler)
        self.api = API(directory)
        self.frontend = frontend.resolve() if frontend is not None else None
        self.token = secrets.token_urlsafe(32)
        self.origin = f"http://127.0.0.1:{self.server_port}"

    def url(self):
        return f"{self.origin}/#{self.token}"


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(25)

    def log_message(self, *args):
        pass

    def respond(self, status, data, media="application/json; charset=utf-8", filename=None):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.desktop_headers()
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def json(self, status, value):
        self.respond(status, encode(value).encode("utf-8"))

    def desktop_headers(self):
        if self.server.frontend is None and self.headers.get("Origin") == DESKTOP_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", DESKTOP_ORIGIN)
            self.send_header("Vary", "Origin")

    def do_OPTIONS(self):
        if (self.server.frontend is not None or self.headers.get("Origin") != DESKTOP_ORIGIN
                or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                or not self.path.startswith(PREFIX)):
            return self.json(403, {"detail": "Недопустимый источник запроса."})
        self.send_response(204)
        self.desktop_headers()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.end_headers()

    def handle_request(self):
        server = self.server
        if self.headers.get("Host") != f"127.0.0.1:{server.server_port}":
            return self.json(403, {"detail": "Недопустимый адрес запроса."})
        url = urlsplit(self.path)
        if not url.path.startswith(PREFIX):
            if server.frontend is None:
                return self.json(404, {"detail": "Ресурс не найден."})
            if self.command not in ("GET", "HEAD"):
                return self.json(405, {"detail": "Метод недоступен."})
            target = (server.frontend / (url.path.lstrip("/") or "index.html")).resolve()
            if not target.is_relative_to(server.frontend) or not target.is_file():
                return self.json(404, {"detail": "Ресурс не найден."})
            return self.respond(200, target.read_bytes(), mimetypes.guess_type(target.name)[0] or "application/octet-stream")
        origin = self.headers.get("Origin")
        auth = self.headers.get("Authorization", "")
        allowed_origin = DESKTOP_ORIGIN if server.frontend is None else server.origin
        if (origin and origin != allowed_origin
                or not hmac.compare_digest(auth.encode(), f"Bearer {server.token}".encode())):
            return self.json(401, {"detail": "Откройте приложение через RoadScope."})
        endpoint = url.path[len(PREFIX):].strip("/").split("/")
        if self.command == "GET" and len(endpoint) == 3 and endpoint[0] == "analyses" and endpoint[2] == "events":
            return self.stream(endpoint[1])
        query = {k: v[-1] for k, v in parse_qs(url.query, max_num_fields=24).items()}
        body = {}
        if self.command == "POST":
            length = int(self.headers.get("Content-Length", 0))
            road_import = len(endpoint) == 4 and endpoint[0] == "areas" and endpoint[2:] == ["roads", "import"]
            raw_upload = endpoint == ["uploads"] or road_import
            maximum = OSM_IMPORT_LIMIT if road_import else IMAGE_LIMIT if raw_upload else 24_000
            if not 0 <= length <= maximum:
                return self.json(413, {"detail": "Превышен максимальный размер запроса."})
            payload = self.rfile.read(length)
            body = payload if raw_upload else (json.loads(payload) if payload else {})
            if not raw_upload and not isinstance(body, dict):
                raise ValueError("Ожидается JSON-объект.")
        result = server.api.dispatch(self.command, endpoint, query, body)
        if isinstance(result, tuple):
            return self.respond(200, *result)
        return self.json(200, result)

    def stream(self, ident):
        run = self.server.api.run(ident)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.desktop_headers()
        self.end_headers()
        previous = None
        for _ in range(120):
            data = encode(run)
            if data != previous:
                self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()
                previous = data
            if run["status"] in TERMINAL:
                break
            time.sleep(0.5)
            run = self.server.api.run(ident)

    def dispatch(self):
        try:
            self.handle_request()
        except ProviderError as exc:
            self.json(exc.status, {"detail": str(exc)})
        except (ValueError, KeyError, TypeError) as exc:
            detail = str(exc) if type(exc) is ValueError else "Проверьте параметры запроса."
            self.json(422, {"detail": detail})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception as exc:
            logging.error("Local API: %s", type(exc).__name__)
            self.json(500, {"detail": "Внутренняя ошибка. Проверьте доступ к рабочей папке и повторите."})

    do_GET = do_HEAD = do_POST = do_DELETE = dispatch


def lock_directory(directory):
    directory.mkdir(parents=True, exist_ok=True)
    stream = (directory / "instance.lock").open("a+b")
    if os.name == "nt":
        import msvcrt
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            stream.close()
            raise SystemExit("RoadScope уже использует эту рабочую папку.") from None
    else:
        import fcntl
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            raise SystemExit("RoadScope уже использует эту рабочую папку.") from None
    return stream


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description="RoadScope local backend")
    data = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "RoadScope"
    parser.add_argument("--data", type=Path, default=data)
    parser.add_argument("--ui", type=Path, default=DEFAULT_UI)
    parser.add_argument("--sidecar", action="store_true")
    options = parser.parse_args()
    with lock_directory(options.data), Server(options.data, None if options.sidecar else options.ui) as server:
        print(encode({"url": server.url()}), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
