"""Servidor HTTP de salud mínimo (solo stdlib), para PaaS con puerto.

Render inyecta `PORT` en los Web Services y hace health checks contra
él. El bot de Discord no necesita HTTP, pero si `PORT` existe,
levantamos un servidor en un hilo daemon:

  GET /        -> 200 texto "ok"
  GET /health  -> 200 JSON {ok, uptime_s, ai_enabled, db_ok}

Es deliberadamente mínimo: no expone datos sensibles ni reemplaza los
logs de Render. En un Background Worker simplemente no se define PORT
y este módulo no se usa.
"""
from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger("bot.health")


def _make_handler(status_fn: Callable[[], dict]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (API de BaseHTTPRequestHandler)
            if self.path.split("?")[0] == "/health":
                try:
                    payload = {"ok": True, **status_fn()}
                except Exception:
                    payload = {"ok": False}
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
            elif self.path.split("?")[0] == "/":
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
            else:
                body = b"not found"
                self.send_response(404)
                self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # silenciar: ya hay logging propio
            pass

    return Handler


def start_health_server(port: int, status_fn: Callable[[], dict],
                        host: str = "0.0.0.0"):
    """Levanta el servidor en un hilo daemon. Devuelve (server, thread)."""
    server = ThreadingHTTPServer((host, int(port)), _make_handler(status_fn))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever,
                              name="health-http", daemon=True)
    thread.start()
    effective = int(server.server_address[1])
    log.info("Servidor de salud escuchando en %s:%s", host, effective)
    return server, thread
