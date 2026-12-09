"""
Dedicated local reverse proxy exposing ONLY the short-lived signed MP3 route
(`GET/HEAD /api/v1/conversation/whatsapp/media/<recording_id>/audio.mp3?token=...`)
for public HTTPS tunneling during local Vonage WhatsApp Sandbox testing.

All other backend routes (`/`, `/docs`, `/api/v1/patients`, `/api/v1/auth`, etc.)
and non-GET/HEAD methods are rejected with 404 Not Found. Signed tokens are
stripped from proxy request logs.
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import urllib.parse

import httpx

ALLOWED_MEDIA_PATH_RE = re.compile(r"^/api/v1/conversation/whatsapp/media/[A-Za-z0-9\-]+/audio\.mp3$")


def make_handler(backend_origin: str):
    cleaned_origin = backend_origin.rstrip("/")

    class SignedMediaOnlyHandler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self._forward(send_body=False)

        def do_GET(self):
            self._forward(send_body=True)

        def do_POST(self):
            self._reject()

        def do_PUT(self):
            self._reject()

        def do_PATCH(self):
            self._reject()

        def do_DELETE(self):
            self._reject()

        def _reject(self):
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"detail":"Not found"}')

        def _forward(self, send_body: bool):
            parsed = urllib.parse.urlsplit(self.path)
            if not ALLOWED_MEDIA_PATH_RE.match(parsed.path):
                self._reject()
                return

            target_url = f"{cleaned_origin}{self.path}"
            try:
                method = "GET" if send_body else "HEAD"
                with httpx.Client(timeout=20.0) as client:
                    upstream = client.request(method, target_url)
            except Exception:
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                if send_body:
                    self.wfile.write(b'{"detail":"Upstream signed media backend unreachable"}')
                return

            self.send_response(upstream.status_code)
            for hdr in ("content-type", "content-length", "accept-ranges", "cache-control", "content-disposition"):
                val = upstream.headers.get(hdr)
                if val:
                    self.send_header(hdr, val)
            self.end_headers()
            if send_body and upstream.content:
                self.wfile.write(upstream.content)

        def log_message(self, format, *args):
            # Redact query string (?token=...) so signed media tokens never appear in logs
            safe_path = urllib.parse.urlsplit(self.path).path
            print(f"[SIGNED_MEDIA_PROXY] {self.command} {safe_path}", flush=True)

    return SignedMediaOnlyHandler


def main():
    parser = argparse.ArgumentParser(description="Signed-media-only local proxy for Vonage WhatsApp sandbox")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--backend", default="http://127.0.0.1:8001")
    args = parser.parse_args()

    handler_cls = make_handler(args.backend)
    server = ThreadingHTTPServer((args.host, args.port), handler_cls)
    print(
        f"[SIGNED_MEDIA_PROXY] Listening on http://{args.host}:{args.port} -> {args.backend} "
        "(signed MP3 route ONLY; all other routes return 404)",
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
