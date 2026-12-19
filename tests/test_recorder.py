"""Tests mit einem lokal erzeugten HLS-Livestream (kein Internet nötig)."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tvrecorder.channels import Channel, find_channel, slugify
from tvrecorder.cli import parse_duration, resolve_window
from tvrecorder.recorder import Recording, sanitize_filename

TZ = ZoneInfo("Europe/Berlin")
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg fehlt")


# -- reine Logik -------------------------------------------------------------

def test_slug_and_lookup():
    assert slugify("Das Erste") == "das-erste"
    assert slugify("BR Fernsehen") == "br-fernsehen"
    assert find_channel("ARD").name == "Das Erste"
    assert find_channel("zdf").resolver == "zdf"
    with pytest.raises(KeyError):
        find_channel("gibtsnicht")


def test_parse_duration():
    assert parse_duration("90") == timedelta(minutes=90)
    assert parse_duration("1h30m") == timedelta(minutes=90)
    assert parse_duration("45s") == timedelta(seconds=45)


def test_window_clock_times():
    now = datetime(2026, 12, 19, 18, 0, tzinfo=TZ)
    s, e = resolve_window("20:15", "21:45", None, TZ, now)
    assert (s.hour, s.minute, e.hour, e.minute, s.day) == (20, 15, 21, 45, 19)
    # über Mitternacht
    s, e = resolve_window("23:30", "01:00", None, TZ, now)
    assert e - s == timedelta(minutes=90) and e.day == 20
    # schon vorbei → morgen
    s, e = resolve_window("08:00", None, timedelta(minutes=30), TZ, now)
    assert s.day == 20 and e - s == timedelta(minutes=30)


def test_sanitize_filename():
    assert sanitize_filename('2026-12-19 2015 ZDF - Krimi: "Teil 1/2"') == "2026-12-19 2015 ZDF - Krimi_ _Teil 1_2_"


# -- Aufnahme gegen lokalen Livestream ----------------------------------------

def _duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True)
    return float(json.loads(out.stdout)["format"]["duration"])


@needs_ffmpeg
def test_records_time_window(live_hls, tmp_path):
    url, _ = live_hls
    now = datetime.now(TZ)
    rec = Recording(
        channel=Channel("Teststream", url), title="Testsendung",
        start=now + timedelta(seconds=2), end=now + timedelta(seconds=10),
        pre_padding=timedelta(seconds=1), post_padding=timedelta(seconds=1),
        output_dir=tmp_path / "out",
    )
    t0 = time.monotonic()
    result = rec.run()
    elapsed = time.monotonic() - t0
    assert result.ok, result.message
    assert result.output.suffix == ".mp4" and "Teststream - Testsendung" in result.output.name
    assert 8 <= _duration(result.output) <= 12.5
    assert 9 <= elapsed <= 16  # ca. 1 s warten + 10 s aufnehmen
    assert not any((tmp_path / "out" / ".parts").iterdir())


@needs_ffmpeg
def test_continues_after_stream_interruption(live_hls, tmp_path, monkeypatch):
    """Bricht ffmpeg ab, wird mit einer neuen Teildatei weitergemacht und am Ende zusammengefügt."""
    url, _ = live_hls
    calls = []
    real = Recording._run_ffmpeg

    def flaky(self, u, part, seconds):
        calls.append(seconds)
        # erster Versuch: nur 4 s aufnehmen, als ob der Stream abgerissen wäre
        return real(self, u, part, 4 if len(calls) == 1 else seconds)

    monkeypatch.setattr(Recording, "_run_ffmpeg", flaky)
    now = datetime.now(TZ)
    rec = Recording(channel=Channel("Teststream", url), start=now, end=now + timedelta(seconds=12),
                    pre_padding=timedelta(0), post_padding=timedelta(0),
                    output_dir=tmp_path / "out", retry_delay=1)
    result = rec.run()
    assert result.ok and result.parts == 2
    assert 9 <= _duration(result.output) <= 12.5


@needs_ffmpeg
def test_stop_keeps_partial_recording(live_hls, tmp_path):
    url, _ = live_hls
    now = datetime.now(TZ)
    rec = Recording(channel=Channel("Teststream", url), start=now, end=now + timedelta(minutes=5),
                    pre_padding=timedelta(0), post_padding=timedelta(0), output_dir=tmp_path / "out")
    threading.Timer(5, rec.stop).start()
    result = rec.run()
    assert result.ok and result.message == "vorzeitig gestoppt"
    # HLS-Live beginnt einige Segmente vor der Live-Kante, daher etwas mehr als 5 s
    assert 2 <= _duration(result.output) <= 10
