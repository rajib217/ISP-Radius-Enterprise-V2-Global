#!/usr/bin/env python3
"""Deterministic HTTP fixture for the FreeRADIUS REST integration test."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _format: str, *args: object) -> None:
        # Never log request bodies: they contain a test PAP password.
        return

    def do_GET(self) -> None:  # noqa: N802
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        if length > 8192:
            self.send_error(413)
            return
        raw = self.rfile.read(length).decode("utf-8")
        form = parse_qs(raw, keep_blank_values=True, strict_parsing=True)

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
            self.send_error(401)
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
    HTTPServer(("127.0.0.1", 18080), Handler).serve_forever()
