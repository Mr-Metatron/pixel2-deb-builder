"""Serve the Pixel 2 proxy settings and the packaged Zashboard."""

from contextlib import ExitStack
import hmac
import ipaddress
import json
import mimetypes
import os
import shutil
import subprocess
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
from urllib.parse import unquote, urlencode, urlsplit

from proxy_stack import CHOICES, MAX_CONFIG, StackError, UNITS, ProxyStack


SETTINGS_ROOT = Path("/usr/share/pixel2-proxy-stack")
ZASHBOARD_ROOT = Path("/usr/share/pixel2-proxy/zashboard")
LAN = tuple(ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
LOCAL = "127.0.0.1"
PORT = 9091


class ProxyHTTPServer(ThreadingHTTPServer):
    def __init__(self, address, token, stack, settings=SETTINGS_ROOT, dashboard=ZASHBOARD_ROOT):
        bind, _ = address
        ip = ipaddress.IPv4Address(bind)
        self.local = bind == LOCAL
        if not self.local and not any(ip in subnet for subnet in LAN):
            raise ValueError("WebUI requires 127.0.0.1 or an RFC 1918 LAN IPv4 address")
        if (token or not self.local) and (
            len(token) < 32 or any(not 33 <= ord(character) <= 126 for character in token)
        ):
            raise ValueError("WebUI token must have at least 32 visible ASCII characters")
        self.token = token
        self.stack = stack
        self.settings = settings
        self.dashboard = dashboard.resolve()
        if not (self.dashboard / "index.html").is_file():
            raise FileNotFoundError(self.dashboard / "index.html")
        super().__init__(address, ProxyHandler)
        port = self.server_port
        self.hosts = {f"{bind}:{port}"}
        if self.local:
            self.hosts.add(f"localhost:{port}")


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class ProxyHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def check_host(self):
        host = self.headers.get("Host")
        if host not in self.server.hosts:
            raise RequestError(HTTPStatus.FORBIDDEN, "Unexpected Host")
        if not self.server.local:
            peer = ipaddress.IPv4Address(self.client_address[0])
            if not any(peer in subnet for subnet in LAN):
                raise RequestError(HTTPStatus.FORBIDDEN, "Private LAN access only")

    def authorize(self):
        allowed = f"http://{self.headers['Host']}"
        if self.headers.get("Origin", allowed) != allowed:
            raise RequestError(HTTPStatus.FORBIDDEN, "Unexpected Origin")
        supplied = self.headers.get("Authorization", "").encode()
        expected = f"Bearer {self.server.token}".encode()
        if self.server.token and not hmac.compare_digest(supplied, expected):
            raise RequestError(HTTPStatus.UNAUTHORIZED, "Enter the management token")

    def headers_for(self, status, media_type, length):
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.headers_for(status, "application/json; charset=utf-8", len(body))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path):
        if not path.is_file():
            raise RequestError(HTTPStatus.NOT_FOUND, "Page not found")
        media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        with path.open("rb") as stream:
            self.headers_for(HTTPStatus.OK, media_type, path.stat().st_size)
            self.end_headers()
            shutil.copyfileobj(stream, self.wfile)

    def read_json(self):
        if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
            raise RequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Use application/json")
        try:
            size = int(self.headers["Content-Length"])
        except (TypeError, ValueError):
            raise RequestError(HTTPStatus.LENGTH_REQUIRED, "Set a valid Content-Length") from None
        if not 0 < size <= 2 * MAX_CONFIG:
            raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request exceeds the size limit")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError("Send a JSON object")
        return data

    def send_dashboard_link(self):
        if not self.server.local or self.server.stack.running_core() != "mihomo":
            raise RequestError(HTTPStatus.CONFLICT, "Open Zashboard over localhost with Mihomo running")
        controller = self.server.stack.controller_info("mihomo")
        query = urlencode({
            "protocol": "http", "hostname": LOCAL, "port": controller["port"],
            "secret": controller["secret"],
            "disableUpgradeCore": 1,
        })
        self.send_json(HTTPStatus.OK, {"url": f"/zashboard/#/setup?{query}"})

    def get(self, path):
        if path in {"/", "/pixel2-settings"}:
            self.send_file(self.server.settings / "settings.html")
        elif path == "/pixel2-settings.js":
            self.send_file(self.server.settings / "settings.js")
        elif path == "/zashboard/assets/pixel2-settings-font.css":
            stylesheet, = (self.server.dashboard / "assets").glob("SarasaUiSC-Regular-*.css")
            self.send_file(stylesheet)
        elif path == "/api/status":
            result = self.server.stack.status()
            result["management"] = {
                "token_required": bool(self.server.token), "dashboard_local": self.server.local,
            }
            self.send_json(HTTPStatus.OK, result)
        elif path == "/api/logs":
            self.authorize()
            logs = {core: self.server.stack.logs(core) for core in UNITS}
            self.send_json(HTTPStatus.OK, logs)
        elif path.startswith("/zashboard/"):
            relative = unquote(path.removeprefix("/zashboard/")) or "index.html"
            asset = (self.server.dashboard / relative).resolve()
            if not asset.is_relative_to(self.server.dashboard):
                raise RequestError(HTTPStatus.NOT_FOUND, "Page not found")
            self.send_file(asset)
        else:
            raise RequestError(HTTPStatus.NOT_FOUND, "Page not found")

    def post(self, path):
        self.authorize()
        data = self.read_json()
        if path == "/api/switch":
            core = data.get("core")
            if core not in CHOICES:
                raise ValueError("Choose mihomo, sing-box, or off")
            self.server.stack.switch(core)
        elif path == "/api/config":
            core, config = data.get("core"), data.get("config")
            if core not in UNITS or not isinstance(config, str):
                raise ValueError("Send a core and a YAML or JSON configuration")
            self.server.stack.import_config(core, config.encode())
        elif path == "/api/dashboard":
            self.send_dashboard_link()
            return
        else:
            raise RequestError(HTTPStatus.NOT_FOUND, "Page not found")
        self.send_json(HTTPStatus.OK, {"ok": True})

    def dispatch(self, method):
        try:
            self.check_host()
            method(urlsplit(self.path).path)
        except RequestError as error:
            self.send_json(error.status, {"error": str(error)})
        except (ValueError, TypeError) as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except (StackError, subprocess.TimeoutExpired) as error:
            self.send_json(HTTPStatus.CONFLICT, {"error": str(error)})
        except OSError as error:
            self.log_error("%s", error)
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Could not access proxy stack files"})

    def do_GET(self):
        self.dispatch(self.get)

    def do_POST(self):
        self.dispatch(self.post)


def main():
    bind = os.environ.get("PIXEL2_PROXY_WEBUI_BIND", LOCAL)
    token = os.environ.get("PIXEL2_PROXY_WEBUI_TOKEN", "")
    stack = ProxyStack()
    with ExitStack() as resources:
        selector = resources.enter_context(DefaultSelector())
        for host in (LOCAL,) if bind == LOCAL else (LOCAL, bind):
            server = resources.enter_context(ProxyHTTPServer((host, PORT), token, stack))
            selector.register(server, EVENT_READ)
        while True:
            for key, _ in selector.select():
                key.fileobj.handle_request()


if __name__ == "__main__":
    main()
