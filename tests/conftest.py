"""Gemeinsame Test-Hilfen: ein lokal erzeugter HLS-Livestream."""

from __future__ import annotations

import functools
import http.server
import subprocess
import threading
import time

import pytest


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def live_hls(tmp_path):
    """Erzeugt einen echten Live-HLS-Stream (Testbild + Ton) und liefert ihn per HTTP aus."""
    hls_dir = tmp_path / "hls"
    hls_dir.mkdir()
    gen = subprocess.Popen([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-re",
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "25", "-c:a", "aac",
        "-f", "hls", "-hls_time", "1", "-hls_list_size", "4",
        "-hls_flags", "delete_segments", str(hls_dir / "live.m3u8"),
    ])
    handler = functools.partial(_QuietHandler, directory=str(hls_dir))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for _ in range(100):
        if (hls_dir / "live.m3u8").exists():
            break
        time.sleep(0.1)
    time.sleep(2)
    yield f"http://127.0.0.1:{server.server_address[1]}/live.m3u8", gen
    server.shutdown()
    gen.terminate()
    gen.wait(5)




@pytest.fixture(autouse=True)
def _own_data_dir(tmp_path, monkeypatch):
    """Jeder Test hat einen eigenen Datenordner (für übernommene Sender)."""
    monkeypatch.setenv("TVREC_DATA", str(tmp_path / "data"))
