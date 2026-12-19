"""EPG-Import, Timer, Serien und Scheduler."""

from __future__ import annotations

import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tvrecorder import db, epg, timers
from tvrecorder.channels import Channel
from tvrecorder.scheduler import Scheduler

CHANNELS = [
    Channel("Das Erste", "http://invalid/ard.m3u8", epg_id="Das.Erste.de"),
    Channel("SWR BW", "http://invalid/swr.m3u8", epg_id="SWR/SR.de"),
    Channel("SR Fernsehen", "http://invalid/sr.m3u8", epg_id="SWR/SR.de"),
]


def xmltv_time(dt: datetime) -> str:
    return dt.strftime("%Y%m%d%H%M%S +0000")


def make_xmltv(base: datetime, entries: list[tuple[str, int, int, str, str | None]]) -> bytes:
    """entries: (xmltv-kanal, start-min, ende-min relativ zu base, titel, untertitel)"""
    out = ['<?xml version="1.0" encoding="UTF-8"?><tv>',
           '<channel id="Das.Erste.de"><display-name>Das Erste</display-name></channel>']
    for ch, s, e, title, sub in entries:
        out.append(f'<programme start="{xmltv_time(base + timedelta(minutes=s))}" '
                   f'stop="{xmltv_time(base + timedelta(minutes=e))}" channel="{ch}">'
                   f'<title lang="de">{title}</title>'
                   + (f'<sub-title lang="de">{sub}</sub-title>' if sub else "")
                   + '<desc lang="de">Zeile 1\\nZeile 2</desc></programme>')
    out.append("</tv>")
    return "".join(out).encode()


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "t.db")


@pytest.fixture
def base():
    # nächste volle Stunde in der Zukunft
    return (datetime.now(timezone.utc) + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)


def load(conn, base, entries):
    return epg.store(conn, epg.parse(make_xmltv(base, entries), CHANNELS))


def test_parse_maps_channels_and_cleans(conn, base):
    n = load(conn, base, [
        ("Das.Erste.de", 0, 90, "Tatort: Stille Nacht", None),
        ("SWR/SR.de", 0, 30, "Landesschau", "Landesschau"),   # Untertitel = Titel
        ("Fremd.de", 0, 30, "Ignorieren", None),
    ])
    assert n == 3  # SWR/SR gehört zu zwei Sendern
    rows = epg.query(conn)
    assert {r["channel"] for r in rows} == {"das-erste", "swr-bw", "sr-fernsehen"}
    swr = [r for r in rows if r["channel"] == "swr-bw"][0]
    assert swr["subtitle"] is None
    ard = [r for r in rows if r["channel"] == "das-erste"][0]
    assert ard["description"] == "Zeile 1\nZeile 2"
    assert ard["stop"] - ard["start"] == 90 * 60


def test_refresh_replaces_future_programmes(conn, base):
    load(conn, base, [("Das.Erste.de", 0, 60, "Alt", None), ("Das.Erste.de", 60, 120, "Alt 2", None)])
    load(conn, base, [("Das.Erste.de", 0, 90, "Neu", None)])
    assert [r["title"] for r in epg.query(conn)] == ["Neu"]


def test_timer_from_programme_and_duplicates(conn, base):
    load(conn, base, [("Das.Erste.de", 0, 90, "Film", None)])
    pid = epg.query(conn)[0]["id"]
    assert timers.add_from_programme(conn, pid)
    assert timers.add_from_programme(conn, pid) is None  # schon vorhanden
    with pytest.raises(timers.TimerError):
        timers.add(conn, "das-erste", 10, 20)  # Vergangenheit


def test_series_exact_prefix_and_repeats(conn, base):
    load(conn, base, [
        ("Das.Erste.de", 0, 90, "Tatort: Stille Nacht", None),
        ("Das.Erste.de", 90, 100, "Tatort-Reportage", None),      # darf nicht passen
        ("Das.Erste.de", 240, 330, "Tatort: Stille Nacht", None),  # Wiederholung
        ("SWR/SR.de", 0, 90, "Tatort: Stille Nacht", None),        # anderer Sender
    ])
    sid = timers.add_series(conn, "Tatort", channel="das-erste", skip_repeats=True)
    assert timers.apply_series(conn) == 1
    assert timers.apply_series(conn) == 0  # idempotent
    t = timers.list_timers(conn)
    assert len(t) == 1 and t[0]["series_id"] == sid

    timers.add_series(conn, "tatort")  # alle Sender, mit Wiederholungen
    assert timers.apply_series(conn) == 3  # Wiederholung + SWR + SR


def test_cancelled_series_timer_is_not_recreated(conn, base):
    load(conn, base, [("Das.Erste.de", 0, 30, "Tagesschau", None)])
    timers.add_series(conn, "Tagesschau")
    timers.apply_series(conn)
    tid = timers.list_timers(conn)[0]["id"]
    timers.cancel(conn, tid)
    assert timers.apply_series(conn) == 0
    assert timers.list_timers(conn) == []


def test_timer_follows_epg_shift(conn, base):
    load(conn, base, [("Das.Erste.de", 0, 90, "Film", None)])
    timers.add_from_programme(conn, epg.query(conn)[0]["id"])
    # neue Datei beginnt (wie in echt) früher und ersetzt damit den alten Stand
    load(conn, base, [("Das.Erste.de", -60, 10, "Vorher", None), ("Das.Erste.de", 10, 100, "Film", None)])
    assert timers.follow_epg(conn) == 1
    t = timers.list_timers(conn)[0]
    assert t["start"] == int((base + timedelta(minutes=10)).timestamp())


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg fehlt")


@needs_ffmpeg
def test_scheduler_runs_timer(conn, tmp_path, live_hls):
    url, _ = live_hls
    ch = Channel("Teststream", url)
    sched = Scheduler(conn, output_dir=tmp_path / "out", pre=timedelta(0), post=timedelta(0),
                      channels=[ch], auto_epg=False)
    now = int(time.time())
    tid = timers.add(conn, ch.id, now + 2, now + 8, "Kurz")
    sched.tick()
    assert timers.status_of(conn, tid) == "recording"
    for _ in range(40):
        if timers.status_of(conn, tid) != "recording":
            break
        time.sleep(0.5)
    row = conn.execute("SELECT * FROM timers WHERE id=?", (tid,)).fetchone()
    assert row["status"] == "done", row["message"]
    assert Path(row["output"]).exists()


@needs_ffmpeg
def test_scheduler_cancel_stops_recording(conn, tmp_path, live_hls):
    url, _ = live_hls
    ch = Channel("Teststream", url)
    sched = Scheduler(conn, output_dir=tmp_path / "out", pre=timedelta(0), post=timedelta(0),
                      channels=[ch], auto_epg=False)
    now = int(time.time())
    tid = timers.add(conn, ch.id, now, now + 300, "Lang")
    sched.tick()
    time.sleep(4)
    timers.cancel(conn, tid)
    sched.tick()
    for _ in range(40):
        if not sched.running:
            break
        time.sleep(0.5)
    row = conn.execute("SELECT * FROM timers WHERE id=?", (tid,)).fetchone()
    assert row["status"] == "cancelled" and row["output"]  # Teilaufnahme bleibt erhalten


def test_recover_after_restart(conn, tmp_path):
    now = int(time.time())
    running = timers.add(conn, "das-erste", now - 60, now + 600, "läuft noch")
    over = timers.add(conn, "das-erste", now - 7200, now + 1, "vorbei")
    conn.execute("UPDATE timers SET status='recording'")
    conn.execute("UPDATE timers SET stop=? WHERE id=?", (now - 3600, over))
    Scheduler(conn, output_dir=tmp_path, pre=timedelta(0), post=timedelta(0),
              channels=CHANNELS, auto_epg=False).recover()
    assert timers.status_of(conn, running) == "scheduled"
    assert timers.status_of(conn, over) == "failed"
