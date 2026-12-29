"""Scriptable local JSON-lines control server and client."""

from __future__ import annotations

import argparse
import json
import socket
import socketserver
import threading
from collections.abc import Callable


class _ControlHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        for raw in self.rfile:
            try:
                request = json.loads(raw)
                if not isinstance(request, dict):
                    raise ValueError("request must be a JSON object")
                response = self.server.dispatch(request)  # type: ignore[attr-defined]
            except Exception as exc:
                response = {"ok": False, "error": str(exc)}
            self.wfile.write(json.dumps(response, separators=(",", ":")).encode() + b"\n")


class ControlServer:
    def __init__(self, host: str, port: int, dispatch: Callable[[dict], dict]):
        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._server = Server((host, port), _ControlHandler)
        self._server.dispatch = dispatch
        self._thread: threading.Thread | None = None

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address
        return str(host), int(port)

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="nodesim-control", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread:
            self._thread.join(2)


def send_request(host: str, port: int, request: dict) -> dict:
    with socket.create_connection((host, port), timeout=5) as connection:
        connection.sendall(json.dumps(request).encode() + b"\n")
        response = connection.makefile("rb").readline()
    return json.loads(response)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Control a running NodeGarden simulator")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    sub = parser.add_subparsers(dest="action", required=True)
    status = sub.add_parser("status")
    status.add_argument("node_id", nargs="?")
    for action in ("silence", "resume", "restart"):
        command = sub.add_parser(action)
        command.add_argument("node_id")
    error = sub.add_parser("error")
    error.add_argument("node_id")
    error.add_argument("measurement_id")
    error.add_argument("--reason", default="read_failed")
    drift = sub.add_parser("drift")
    drift.add_argument("node_id")
    drift.add_argument("measurement_id")
    drift.add_argument("target", type=float)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    request = {key: value for key, value in vars(args).items() if key not in {"host", "port"} and value is not None}
    response = send_request(args.host, args.port, request)
    print(json.dumps(response, indent=2))
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
