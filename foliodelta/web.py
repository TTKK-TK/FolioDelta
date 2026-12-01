"""Small local-only web interface for reviewing two user-selected files."""

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from .compare import compare_documents
from .ooxml import read_docx
from .report import REPORT_SCRIPT_SHA, REPORT_STYLE_SHA, render_html
from .review_docx import render_review_docx

MAX_INPUT = 32 * 1024 * 1024
REVIEW_BUNDLE = "application/vnd.foliodelta.review-bundle"
VIEWS = {"accepted", "original"}


def _name(header, default):
    text = unquote(header or "").replace("\\", "/").split("/")[-1]
    return (
        "".join(character for character in text if character.isprintable())[:180]
        or default
    )


class ReviewServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port=0):
        self.token = secrets.token_urlsafe(32)
        self.capacity = threading.BoundedSemaphore(2)
        super().__init__(("127.0.0.1", port), ReviewHandler)
        self.address_text = f"127.0.0.1:{self.server_address[1]}"
        self.base_url = "http://" + self.address_text


class ReviewHandler(BaseHTTPRequestHandler):
    server_version = "FolioDelta"
    timeout = 35

    def log_message(self, format, *args):
        # Uploaded filenames and report contents stay out of the access log.
        pass

    def answer(self, code, data, mime, *, policy=None, html_length=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if policy:
            self.send_header("Content-Security-Policy", policy)
        if html_length is not None:
            self.send_header("X-Folio-HTML-Bytes", str(html_length))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def problem(self, code, message):
        self.answer(
            code,
            json.dumps({"error": message}, ensure_ascii=False).encode(),
            "application/json; charset=utf-8",
        )

    def valid_host(self):
        if self.headers.get("Host") != self.server.address_text:
            self.problem(403, "Open the loopback URL printed in the terminal.")
            return False
        return True

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.valid_host():
            return
        path = urlsplit(self.path).path
        routes = {
            "/": ("index.html", "text/html"),
            "/app.js": ("app.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
        }
        if path not in routes:
            return self.problem(404, "Not found.")
        name, mime = routes[path]
        body = files("foliodelta").joinpath("ui").joinpath(name).read_bytes()
        if path == "/":
            body = body.replace(b"__FOLIO_TOKEN__", self.server.token.encode("ascii"))
        policy = (
            f"default-src 'none'; script-src 'self' '{REPORT_SCRIPT_SHA}'; "
            f"style-src 'self' '{REPORT_STYLE_SHA}'; connect-src 'self'; "
            "frame-src blob:; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        self.answer(200, body, mime + "; charset=utf-8", policy=policy)

    def do_POST(self):
        if not self.valid_host():
            return
        if urlsplit(self.path).path != "/compare":
            return self.problem(404, "Not found.")
        origin = self.headers.get("Origin")
        supplied = self.headers.get("X-Folio-Token", "")
        if origin not in (None, self.server.base_url) or not secrets.compare_digest(
            supplied.encode("utf-8"), self.server.token.encode("ascii")
        ):
            return self.problem(403, "Refresh the local comparison page.")
        if self.headers.get_content_type() != "application/octet-stream":
            return self.problem(415, "Select two DOCX files.")
        try:
            total = int(self.headers["Content-Length"])
            split = int(self.headers["X-Folio-First-Bytes"])
        except (TypeError, ValueError):
            return self.problem(400, "Missing file sizes.")
        if not 0 < split <= MAX_INPUT or not 0 < total - split <= MAX_INPUT:
            return self.problem(
                413, "Please select two non-empty files of up to 32 MiB each."
            )
        views = [
            self.headers.get(key, "accepted")
            for key in ("X-Folio-Before-View", "X-Folio-After-View")
        ]
        if any(view not in VIEWS for view in views):
            return self.problem(400, "Unknown revision view.")
        if not self.server.capacity.acquire(blocking=False):
            return self.problem(
                503, "Two comparisons are already running. Try again shortly."
            )
        try:
            before = self.rfile.read(split)
            after = self.rfile.read(total - split)
            if len(before) != split or len(after) != total - split:
                return self.problem(400, "The file transfer was incomplete.")
            docs = [
                read_docx(data, revision_view=view)
                for data, view in zip((before, after), views)
            ]
            report = compare_documents(
                *docs, include_equal=self.headers.get("X-Folio-Include-Equal") == "1"
            )
            names = [
                _name(self.headers.get(k), d)
                for k, d in (("X-Folio-Before", "Before"), ("X-Folio-After", "After"))
            ]
            rendered = render_html(report, before_name=names[0], after_name=names[1])
            html = rendered.encode("utf-8")
            if self.headers.get("Accept") == REVIEW_BUNDLE:
                packet = render_review_docx(report, before_name=names[0], after_name=names[1])
                self.answer(200, html + packet, REVIEW_BUNDLE, html_length=len(html))
            else:
                self.answer(200, html, "text/html; charset=utf-8")
        except (ValueError, TypeError, OSError, BadZipFile, ParseError) as error:
            if not isinstance(error, (BrokenPipeError, ConnectionResetError)):
                self.problem(422, str(error))
        finally:
            self.server.capacity.release()


def serve(port=0, open_browser=False):
    with ReviewServer(port) as server:
        print("FolioDelta: " + server.base_url + "/", flush=True)
        if open_browser:
            import webbrowser

            webbrowser.open(server.base_url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
