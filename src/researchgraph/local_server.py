"""Loopback-only workbench. The public shell carries no run data or session key."""

import json
import secrets
import sqlite3
import webbrowser
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .dashboard import render_page
from .studio import Refusal, Studio


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def respond(self, status, body, mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get_all("Host") != [self.server.host] or self.path != "/":
            return self.respond(404, b"{}")
        self.respond(200, self.server.shell, "text/html")

    def do_POST(self):
        def reply(code, obj):
            self.respond(code, json.dumps(obj, ensure_ascii=True, allow_nan=False).encode())

        allowed = (
            self.path == "/api"
            and self.headers.get_all("Host") == [self.server.host]
            and self.headers.get_all("Origin") == ["http://" + self.server.host]
            and self.headers.get_content_type() == "application/json"
            and not self.headers.get("Transfer-Encoding")
            and len(self.headers.get_all("Content-Length", [])) == 1
            and secrets.compare_digest(
                self.headers.get("X-Session", "").encode(), self.server.key.encode()
            )
        )
        if not allowed:
            return reply(403, {"error": "会话已失效，请使用终端中的工作台链接重新打开。"})
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 131072:
                raise ValueError
            payload = json.loads(self.rfile.read(length).decode("utf8"))
            result = self.server.studio.dispatch(payload)
        except Refusal as exc:
            return reply(409, {"error": str(exc), "code": exc.code})
        except (ValueError, TypeError, RecursionError, OverflowError):
            return reply(
                400,
                {
                    "error": "请检查主题、关键词、分类、推荐数量和模型设置。",
                    "code": "invalid",
                },
            )
        except (OSError, sqlite3.Error):
            return reply(
                500,
                {
                    "error": "无法读取或写入本地数据，请检查目录权限和数据库。",
                    "code": "storage",
                },
            )
        except Exception:
            return reply(
                500,
                {
                    "error": "任务未完成，请先刷新查看结果，避免重复调用。",
                    "code": "unexpected",
                },
            )
        reply(200, result)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = False
    block_on_close = True

    def __init__(self, studio: Studio, port=0):
        self.key = secrets.token_urlsafe(32)
        self.studio = studio
        self.shell = render_page({"studio": True}, live=True).encode()
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address):
        # Never print raw HTTP requests, user input or paths.
        pass


def serve(config, *, demo, port, launch, scheduler=None, local_timezone=None):
    if not 0 <= port <= 65535:
        raise ValueError
    if scheduler is None and not demo:
        from .scheduling import default_scheduler

        scheduler = default_scheduler()
    with LocalServer(
        Studio(config, demo, scheduler=scheduler, local_timezone=local_timezone), port
    ) as server:
        url = f"http://{server.host}/#{server.key}"
        print(
            "Local studio. Keep this private link on this device. Ctrl+C to stop.", flush=True
        )
        if not launch or not webbrowser.open(url):
            print(url, flush=True)
        with suppress(KeyboardInterrupt):
            server.serve_forever()
    return 0
