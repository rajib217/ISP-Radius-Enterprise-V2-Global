"""Deterministic HTTP fixture for the FreeRADIUS REST integration test."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs


class Handler(BaseHTTPRequestHandler):
    def unauthorized(self) -> None:
        # FreeRADIUS rlm_rest interprets the HTTP status. Do not send the
        # BaseHTTPRequestHandler HTML error page as an invalid REST payload.
        self.send_response(401)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, message: str, *args: object) -> None:
        # The request line is safe; request bodies are deliberately never logged.
        print(message % args, flush=True)

    def do_GET(self) -> None:
        self.send_error(404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 8192:
            self.send_error(413)
            return
        raw = self.rfile.read(length).decode("utf-8")
        try:
            form = parse_qs(raw, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            self.send_error(400)
            return

        if self.path == "/radius/authorize":
            if (
                form.get("username") == ["integration-user"]
                and form.get("nas_ip") == ["127.0.0.1"]
            ):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    b'{"Reply-Message":{"op":":=","value":["integration-authorized"]}}'
                )
                return
            self.unauthorized()
            return

        if self.path == "/radius/authenticate":
            if (
                form.get("username") == ["integration-user"]
                and form.get("password") == ["correct-test-password"]
                and form.get("nas_ip") == ["127.0.0.1"]
            ):
                self.send_response(204)
                self.end_headers()
                return
            self.send_error(401)
            return

        if self.path == "/radius/accounting":
            if (
                form.get("username") == ["integration-user"]
                and form.get("nas_ip") == ["127.0.0.1"]
                and form.get("acct_session_id") == ["integration-session"]
                and form.get("acct_status_type") == ["Start"]
            ):
                self.send_response(204)
                self.end_headers()
                return
            self.send_error(400)
            return

        self.send_error(404)


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", 18080), Handler)
    # HTTPServer binds its socket during construction. Announce readiness only
    # after that bind succeeds so the integration harness cannot start
    # FreeRADIUS against a not-yet-listening mock service.
    print("Mock REST API ready", flush=True)
    server.serve_forever()
