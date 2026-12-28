#!/usr/bin/env python
"""The app's own small web server. The app window (or a browser) shows what it serves.

It listens on this computer only (127.0.0.1) and answers only to the window that was
started with it: every request must carry the key the app made at start-up. All the
work is in app/engine.py; this file only passes requests to it.

    python app/server.py --port 8600            (the Mac/Windows app starts it like this)

Environment: CNP_CONDA_BASE = the install's conda folder (required);
CNP_APP_KEY = the key (optional when testing by hand; then none is asked for).
Runs in the `gui` environment and uses only what Python itself ships with: a freshly
built install has no web-server package to lean on (found on the first real setup,
2026-12-27, where `tornado` was missing).
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import signal
import sys
import threading
import traceback
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import engine  # noqa: E402

KEY = os.environ.get("CNP_APP_KEY", "")
MAX_BODY = 100 * 1024 * 1024
ASSET_TYPES = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png"}

# name -> (function, argument names). Every call is a POST with a JSON body.
CALLS = {
    "home": (engine.home, []),
    "folder": (engine.folder_info, ["folder"]),
    "example": (engine.make_example, []),
    "pick_folder": (engine.pick_folder, []),
    "check": (engine.check, ["folder", "sensor", "profile", "force", "fps", "skip_start"]),
    "start": (engine.start, ["folder", "sensor", "profile", "force", "delete_bin", "fps", "skip_start"]),
    "stop": (engine.stop, ["folder"]),
    "status": (engine.run_status, ["folder"]),
    "active_runs": (engine.active_runs, []),
    "recordings": (engine.recordings, ["folder"]),
    "cells": (engine.cells, ["folder", "rec"]),
    "firings": (engine.firings, ["folder", "rec"]),
    "trace": (engine.trace, ["folder", "rec", "roi"]),
    "compare_info": (engine.compare_info, ["folder"]),
    "compare": (engine.compare, ["folder", "groups", "layers", "by", "only", "plate", "excluded"]),
    "save_map": (engine.save_map, ["folder", "layers", "plate", "by", "only", "excluded"]),
    "other_maps": (engine.other_maps, ["folder"]),
    "clumping": (engine.clumping, ["folder"]),
    "pick_picture": (engine.pick_picture, []),
    "clump_check": (engine.clump_check, ["path", "um_per_px"]),
    "clump_limit": (engine.set_clump_limit, ["value"]),
    "paired_info": (engine.paired_info, []),
    "across": (engine.across, ["folders", "by", "only"]),
    "change": (engine.change, ["before", "after", "by", "only"]),
    "series": (engine.series, ["points", "by", "only"]),
    "suggest_skip": (engine.suggest_skip, ["folder"]),
    "slide_list": (engine.slide_list, ["source"]),
    "slides": (engine.slides, ["source", "picks", "per_slide", "transparent", "heading", "pptx", "paper"]),
    "profiles": (engine.profiles, []),
    "save_profile": (engine.save_profile, ["profile", "overwrite"]),
    "delete_profile": (engine.delete_profile, ["name"]),
    "preview_movies": (engine.preview_movies, ["folder"]),
    "preview": (engine.preview, ["folder", "movie", "profile", "area", "fps"]),
    "pairs": (engine.pairs, ["folder", "rec"]),
    "movie_prepare": (engine.movie_prepare, ["folder", "rec"]),
    "queue": (engine.queue_info, []),
    "queue_add": (engine.queue_add, ["folder", "sensor", "profile", "force", "delete_bin", "fps", "skip_start"]),
    "queue_remove": (engine.queue_remove, ["folder"]),
    "save_picture": (engine.save_picture, ["folder", "name", "data"]),
    "report": (engine.report, ["folder"]),
    "suspects": (engine.suspects, ["folder"]),
    "methods": (engine.methods, ["folder"]),
    "plan_info": (engine.plan_info, []),
    "plan": (engine.plan, ["kind", "source", "aims", "own"]),
    "open": (engine.open_path, ["path"]),
    "classic": (engine.classic_page, []),
}

_httpd = None


def quit_server() -> dict:
    """Stop this server. The Windows window program asks for this when its window closes
    (Windows has no polite stop signal); an analysis that is running is not touched."""
    if _httpd is not None:
        threading.Timer(0.2, _httpd.shutdown).start()        # after this answer has gone out
    return {"ok": True}


CALLS["quit"] = (quit_server, [])


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8", "replace"), b.encode("utf-8", "replace"))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CaDence"
    sys_version = ""

    def log_message(self, *args):          # the app keeps its own log; no line per request
        pass

    def answer(self, code: int, body: bytes = b"", kind: str = "text/plain; charset=utf-8", **headers):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def let_in(self, path: str, query: dict) -> bool:
        """Only this computer, and only the window that holds the key."""
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        if not KEY:
            return True
        try:
            cookie = SimpleCookie(self.headers.get("Cookie") or "")
            have = cookie["cnp_key"].value if "cnp_key" in cookie else ""
        except Exception:
            have = ""
        if same(have, KEY):
            return True
        return path == "/" and same(query.get("key", [""])[0], KEY)

    def do_GET(self):
        try:
            url = urlsplit(self.path)
            path, query = unquote(url.path), parse_qs(url.query)
            if path == "/alive":
                return self.answer(200, b"ok")
            if not self.let_in(path, query):
                return self.answer(403)
            if path == "/":
                if "key" in query:          # keep the key out of the address after the first load
                    return self.answer(302, Location="/",
                                       Set_Cookie=f"cnp_key={KEY}; HttpOnly; Path=/; SameSite=Strict")
                return self.answer(200, (HERE / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
            m = re.fullmatch(r"/web/([A-Za-z0-9_.-]+)", path)
            if m:
                f = (HERE / "web" / m[1]).resolve()
                if HERE / "web" not in f.parents or not f.is_file() or f.suffix not in ASSET_TYPES:
                    return self.answer(404)
                return self.answer(200, f.read_bytes(), ASSET_TYPES[f.suffix] + "; charset=utf-8")
            one = lambda k, d=None: query.get(k, [d])[0]      # noqa: E731
            if path == "/picture":
                if one("file"):
                    return self.answer(200, engine.png_file(one("file")), "image/png")
                return self.answer(200, engine.picture(one("folder"), one("rec"), one("kind", "mean")), "image/png")
            if path == "/movie":
                return self.answer(200, engine.movie_bytes(one("folder"), one("rec")), "application/octet-stream")
            return self.answer(404)
        except engine.Problem:
            self.answer(404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            try:
                self.answer(500)
            except Exception:
                pass

    def do_POST(self):
        try:
            url = urlsplit(self.path)
            path = unquote(url.path)
            size = int(self.headers.get("Content-Length") or 0)
            if size < 0 or size > MAX_BODY:
                self.close_connection = True
                return self.answer(413)
            body = self.rfile.read(size) if size else b""
            if not self.let_in(path, {}):
                return self.answer(403)
            m = re.fullmatch(r"/call/([a-z_]+)", path)
            if not m or m[1] not in CALLS:
                return self.answer(404)
            if self.headers.get("X-CNP") != "1":      # a plain web form cannot send this
                return self.answer(403)
            fn, names = CALLS[m[1]]
            try:
                given = json.loads(body or b"{}")
                out = {"ok": True, "result": fn(*[given.get(n) for n in names])}
            except engine.Problem as exc:
                out = {"ok": False, "problem": str(exc)}
            except Exception as exc:
                traceback.print_exc()
                out = {"ok": False, "problem": f"Something went wrong inside the program "
                                               f"({type(exc).__name__}: {exc})."}
            self.answer(200, json.dumps(out).encode(), "application/json; charset=utf-8")
        except (BrokenPipeError, ConnectionResetError):
            pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):     # a window that went away is not an error
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8600)
    args = ap.parse_args()
    try:
        engine.conda_base()
    except engine.Problem as exc:
        sys.exit(str(exc))
    global _httpd
    httpd = _httpd = Server(("127.0.0.1", args.port), Handler)
    print(f"CaDence is ready at http://127.0.0.1:{args.port}/", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=httpd.shutdown, daemon=True).start())
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        engine.shut_down()
    return 0


if __name__ == "__main__":
    sys.exit(main())
