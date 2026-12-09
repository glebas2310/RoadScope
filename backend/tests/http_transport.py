"""In-memory HTTP transport for tests on hosts that restrict loopback sockets."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
from pathlib import Path

from backend.app.server import DEFAULT_UI, Handler, Server


def request(server, method, target, headers=None, body=b""):
    headers = {key.lower(): value for key, value in (headers or {}).items()}
    headers["host"] = f"127.0.0.1:{server.server_port}"
    if body:
        headers["content-length"] = str(len(body))
    header_lines = "".join(f"{key}: {value}\r\n" for key, value in headers.items())
    raw = f"{method} {target} HTTP/1.0\r\n{header_lines}\r\n".encode() + body
    source, destination = io.BytesIO(raw), io.BytesIO()

    class MemoryHandler(Handler):
        def setup(self):
            self.rfile = source
            self.wfile = destination

        def finish(self):
            pass

    MemoryHandler(None, ("127.0.0.1", 0), server)
    head, _, payload = destination.getvalue().partition(b"\r\n\r\n")
    start, *response_headers = head.decode("latin1").split("\r\n")
    response = dict(tuple(field.split(": ", 1)) for field in response_headers if ": " in field)
    return int(start.split()[1]), response, payload


def main():
    with Server(Path(sys.argv[1]), DEFAULT_UI) as server:
        print(json.dumps({"url": server.url()}), flush=True)
        for message in sys.stdin:
            item = json.loads(message)
            with contextlib.redirect_stdout(sys.stderr):
                status, headers, payload = request(server, item["method"], item["target"],
                                                   item.get("headers"), base64.b64decode(item.get("body", "")))
            print(json.dumps({"id": item["id"], "status": status, "headers": headers,
                              "body": base64.b64encode(payload).decode()}), flush=True)


if __name__ == "__main__":
    main()
