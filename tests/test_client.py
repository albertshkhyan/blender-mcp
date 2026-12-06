from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest

from blender_mcp.client import BlenderClient, BlenderCommandError, BlenderConnectionError
from blender_mcp.protocol import token_path

TOKEN = "test-token"


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # token_path() is under the home folder; keep tests away from the real one.
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def _write_token(port: int, token: str) -> None:
    path = token_path(port)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token + "\n", encoding="utf-8")


class FakeBlender:
    """Tiny stand-in that speaks one JSON object per line."""

    def __init__(self, responses: list[dict], *, close_after_each: bool = False) -> None:
        self._responses = list(responses)
        self._close_after_each = close_after_each
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._handlers: list[threading.Thread] = []
        self.received: list[dict] = []
        self.port = 0

    def __enter__(self) -> FakeBlender:
        self._thread.start()
        if not self._ready.wait(2):
            raise RuntimeError("fake Blender server did not start")
        return self

    def __exit__(self, *args: object) -> None:
        self._stop.set()
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
        except OSError:
            pass
        self._thread.join(timeout=2)
        for handler in self._handlers:
            handler.join(timeout=2)

    def _serve(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(5)
        server.settimeout(0.2)
        self.port = server.getsockname()[1]
        self._ready.set()
        try:
            while not self._stop.is_set():
                try:
                    conn, _address = server.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                handler = threading.Thread(target=self._handle, args=(conn,), daemon=True)
                self._handlers.append(handler)
                handler.start()
        finally:
            server.close()

    def _handle(self, conn: socket.socket) -> None:
        pending = bytearray()
        conn.settimeout(0.5)
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except TimeoutError:
                    continue
                if not chunk:
                    break
                pending.extend(chunk)
                while b"\n" in pending:
                    index = pending.find(b"\n")
                    raw = bytes(pending[:index])
                    del pending[: index + 1]
                    if not raw.strip():
                        continue
                    self.received.append(json.loads(raw))
                    if not self._responses:
                        response = {"status": "error", "message": "no scripted response"}
                    else:
                        response = self._responses.pop(0)
                    conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
                    if self._close_after_each:
                        return
        finally:
            conn.close()


def _wait_until_closed(client: BlenderClient) -> None:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if client._remote_closed():
            return
        time.sleep(0.01)
    raise AssertionError("Blender socket stayed open")


def test_send_returns_result_and_keeps_the_connection() -> None:
    script = [
        {"status": "success", "result": {"ok": True}},
        {"status": "success", "result": {"scene": "Scene"}},
    ]
    with FakeBlender(script) as fake:
        client = BlenderClient("127.0.0.1", fake.port, token=TOKEN)
        assert client.send("ping") == {"ok": True}
        assert client.send("get_scene_info") == {"scene": "Scene"}
        client.close()


def test_command_error_keeps_the_socket_usable() -> None:
    script = [
        {"status": "error", "message": "object not found: Missing"},
        {"status": "success", "result": {"ok": True}},
    ]
    with FakeBlender(script) as fake:
        client = BlenderClient("127.0.0.1", fake.port, token=TOKEN)
        with pytest.raises(BlenderCommandError, match="object not found: Missing"):
            client.send("get_object_info", {"name": "Missing"})
        assert client.send("ping") == {"ok": True}
        client.close()


def test_reconnects_when_blender_closes_the_socket() -> None:
    script = [
        {"status": "success", "result": {"n": 1}},
        {"status": "success", "result": {"n": 2}},
    ]
    with FakeBlender(script, close_after_each=True) as fake:
        client = BlenderClient("127.0.0.1", fake.port, token=TOKEN)
        assert client.send("ping") == {"n": 1}
        _wait_until_closed(client)
        assert client.send("ping") == {"n": 2}
        client.close()


def test_unreadable_response_drops_the_connection() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(2)
    port = server.getsockname()[1]

    def serve_array() -> None:
        conn, _address = server.accept()
        line = b""
        while b"\n" not in line:
            chunk = conn.recv(1024)
            if not chunk:
                break
            line += chunk
        conn.sendall(b"[1]\n")
        conn.close()
        server.close()

    thread = threading.Thread(target=serve_array)
    thread.start()
    client = BlenderClient("127.0.0.1", port, token=TOKEN)
    with pytest.raises(BlenderConnectionError, match="unreadable response"):
        client.send("ping")
    thread.join(timeout=2)


def test_connection_refused_names_the_address() -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    client = BlenderClient("127.0.0.1", port)
    with pytest.raises(BlenderConnectionError, match=f"127.0.0.1:{port}"):
        client.send("ping")


def test_every_command_carries_the_token() -> None:
    script = [{"status": "success", "result": {}}, {"status": "success", "result": {}}]
    with FakeBlender(script) as fake:
        client = BlenderClient("127.0.0.1", fake.port, token=TOKEN)
        client.send("ping")
        client.send("get_scene_info", {"x": 1})
        client.close()
    assert [command["token"] for command in fake.received] == [TOKEN, TOKEN]
    assert fake.received[1]["params"] == {"x": 1}


def test_reads_the_token_file_again_after_a_reconnect() -> None:
    script = [{"status": "success", "result": {}}, {"status": "success", "result": {}}]
    with FakeBlender(script, close_after_each=True) as fake:
        _write_token(fake.port, "first")
        client = BlenderClient("127.0.0.1", fake.port)
        client.send("ping")
        _wait_until_closed(client)
        _write_token(fake.port, "second")
        client.send("ping")
        client.close()
    assert [command["token"] for command in fake.received] == ["first", "second"]


def test_explicit_token_wins_over_the_file() -> None:
    with FakeBlender([{"status": "success", "result": {}}]) as fake:
        _write_token(fake.port, "from-file")
        client = BlenderClient("127.0.0.1", fake.port, token="from-env")
        client.send("ping")
        client.close()
    assert fake.received[0]["token"] == "from-env"


def test_missing_token_file_names_the_path() -> None:
    with FakeBlender([]) as fake:
        client = BlenderClient("127.0.0.1", fake.port)
        with pytest.raises(BlenderConnectionError, match="no token at") as caught:
            client.send("ping")
    assert str(token_path(fake.port)) in str(caught.value)
    assert fake.received == []
