#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地前端边缘：托管 frontend/dist 生产构建，并把 /api/ 反代到后端 13020。

与 frontend/nginx.conf 的路由同构（`/api/` -> backend:13020，`/` -> dist SPA），
用于无 Docker 环境下对生产构建做页面侧冒烟。纯标准库。

用法：python3 tools/serve_frontend.py [--port 8020] [--backend http://127.0.0.1:13020]
"""
from __future__ import annotations

import argparse
import http.client
import mimetypes
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend" / "dist"

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
              "te", "trailers", "transfer-encoding", "upgrade", "content-length", "host"}


class EdgeHandler(BaseHTTPRequestHandler):
    backend: str = "http://127.0.0.1:13020"

    def log_message(self, fmt: str, *args) -> None:  # 简洁日志
        sys.stdout.write(f"[edge] {self.address_string()} {fmt % args}\n")
        sys.stdout.flush()

    # ---- API 反向代理 ----
    def _proxy(self) -> None:
        parsed = urllib.parse.urlsplit(self.backend)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        fwd_headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
        fwd_headers["Host"] = parsed.netloc
        try:
            conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=180)
            conn.request(self.command, self.path, body=body, headers=fwd_headers)
            resp = conn.getresponse()
            data = resp.read()
        except Exception as ex:  # noqa: BLE001
            msg = f'{{"detail":"edge proxy failed: {ex}"}}'.encode("utf-8")
            self.send_response(502)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() in HOP_BY_HOP:
                continue
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)
        conn.close()

    # ---- 静态资源 ----
    def _static(self) -> None:
        rel = urllib.parse.urlparse(self.path).path.lstrip("/")
        target = (DIST / rel).resolve()
        try:
            target.relative_to(DIST.resolve())
        except ValueError:
            self.send_error(403)
            return
        if target.is_dir() or not target.exists():
            target = DIST / "index.html"  # SPA 回退
        data = target.read_bytes()
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix in (".js", ".mjs"):
            ctype = "text/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path.startswith("/api/"):
            self._proxy()
        else:
            self._static()

    def do_POST(self) -> None:
        if self.path.startswith("/api/"):
            self._proxy()
        else:
            self.send_error(405)

    def do_HEAD(self) -> None:
        self.do_GET()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8020)
    ap.add_argument("--backend", default="http://127.0.0.1:13020")
    args = ap.parse_args()
    if not (DIST / "index.html").exists():
        print(f"缺少 {DIST}/index.html，请先在 frontend 下 npm run build", file=sys.stderr)
        return 2
    EdgeHandler.backend = args.backend
    server = ThreadingHTTPServer(("0.0.0.0", args.port), EdgeHandler)
    print(f"[edge] dist={DIST}", flush=True)
    print(f"[edge] http://0.0.0.0:{args.port} -> api proxy {args.backend}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
