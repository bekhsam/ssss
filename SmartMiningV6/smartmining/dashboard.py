"""Tableau de bord local http://127.0.0.1:<port> (aucune exposition reseau).

Protections : ecoute sur 127.0.0.1 uniquement, verification de l'en-tete Host (anti DNS-rebinding),
jeton aleatoire obligatoire pour les actions POST (anti-CSRF), Content-Security-Policy stricte."""
from __future__ import annotations

import http.server
import json
import logging
import pathlib
import secrets
import threading

log = logging.getLogger("smartmining.dashboard")
STATIC = pathlib.Path(__file__).with_name("static")


def make_handler(engine, token: str, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class H(http.server.BaseHTTPRequestHandler):
        server_version = "SmartMining"

        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self):
            return self.headers.get("Host", "") in allowed_hosts

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, b'{"error":"host"}')
            path = self.path.split("?", 1)[0]
            if path == "/":
                html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", token)
                return self._send(200, html.encode(), "text/html")
            if path in ("/app.js", "/style.css"):
                ctype = "application/javascript" if path.endswith(".js") else "text/css"
                return self._send(200, (STATIC / path[1:]).read_bytes(), ctype)
            if path == "/api/state":
                try:
                    body = json.dumps(engine.snapshot(), default=str).encode()
                except Exception as e:
                    log.exception("snapshot")
                    return self._send(500, json.dumps({"error": str(e)}).encode())
                return self._send(200, body)
            self._send(404, b'{"error":"not found"}')

        def do_POST(self):
            if not self._host_ok() or not secrets.compare_digest(self.headers.get("X-Token", ""), token):
                return self._send(403, b'{"error":"forbidden"}')
            actions = {"/api/pause": lambda: engine.pause("dashboard"), "/api/resume": lambda: engine.resume("dashboard"),
                       "/api/restart": lambda: engine.restart_miner("dashboard"), "/api/stop": lambda: engine.pause("dashboard-arret")}
            fn = actions.get(self.path)
            if not fn:
                return self._send(404, b'{"error":"not found"}')
            fn()
            self._send(200, b'{"ok":true}')

    return H


def serve(engine, port: int) -> http.server.ThreadingHTTPServer:
    token = secrets.token_urlsafe(24)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(engine, token, port))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True, name="dashboard").start()
    log.info("Tableau de bord : http://127.0.0.1:%s", port)
    return srv
