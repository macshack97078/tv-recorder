"""Dauerläufer: hält das EPG aktuell und startet Timer pünktlich."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import epg, timers
from .channels import Channel, find_channel, load_channels
from .recorder import Recording

log = logging.getLogger(__name__)

TICK = 15            # Sekunden zwischen zwei Durchläufen
LEAD = 60            # so viele Sekunden vor dem Vorlauf wird der Aufnahme-Thread gestartet


class Scheduler:
    def __init__(self, conn: sqlite3.Connection, *, output_dir: Path, pre: timedelta, post: timedelta,
                 container: str = "mp4", tz: str = "Europe/Berlin", channels: list[Channel] | None = None,
                 epg_url: str = epg.EPG_URL, auto_epg: bool = True) -> None:
        self.conn = conn
        self.output_dir = Path(output_dir)
        self.pre, self.post = pre, post
        self.container = container
        self.tz = ZoneInfo(tz)
        self._channels = channels  # None: bei jedem Zugriff neu lesen (übernommene Sender)
        self.epg_url = epg_url
        self.auto_epg = auto_epg
        self.running: dict[int, tuple[Recording, threading.Thread]] = {}
        self.lock = threading.Lock()
        self.shutdown = threading.Event()
        self._last_epg_try = 0.0

    # -- Start / Ende ------------------------------------------------------
    def recover(self) -> None:
        """Nach einem Neustart: abgebrochene Aufnahmen wieder einplanen, sofern noch Zeit ist."""
        now = time.time()
        for t in self.conn.execute("SELECT * FROM timers WHERE status='recording'").fetchall():
            if t["stop"] + self.post.total_seconds() > now:
                timers.set_status(self.conn, t["id"], "scheduled", message="nach Neustart fortgesetzt")
            else:
                timers.set_status(self.conn, t["id"], "failed", message="durch Neustart unterbrochen")

    def run_forever(self) -> None:
        self.recover()
        log.info("Scheduler läuft (Aufnahmen nach %s)", self.output_dir)
        while not self.shutdown.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Fehler im Scheduler")
            self.shutdown.wait(TICK)
        self.stop_all()

    def stop_all(self) -> None:
        with self.lock:
            items = list(self.running.values())
        for rec, _ in items:
            rec.stop()
        for _, th in items:
            th.join(60)

    # -- Ein Durchlauf -----------------------------------------------------
    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        if self.auto_epg and epg.needs_update(self.conn) and now - self._last_epg_try > 900:
            self._last_epg_try = now
            try:
                epg.update(self.conn, self.epg_url, self.channels)
            except Exception as e:  # Netzwerk: später erneut
                log.warning("EPG-Aktualisierung fehlgeschlagen: %s", e)
        created = timers.apply_series(self.conn, int(now))
        moved = timers.follow_epg(self.conn, int(now))
        if created or moved:
            log.info("Serien: %d neue Timer, %d verschoben", created, moved)

        # laufende Aufnahmen abbrechen, die der Nutzer gelöscht hat
        with self.lock:
            for tid, (rec, _) in list(self.running.items()):
                if timers.status_of(self.conn, tid) in ("cancelled", None):
                    log.info("Timer %d abgebrochen", tid)
                    rec.stop()

        horizon = int(now + self.pre.total_seconds() + LEAD)
        for t in timers.due(self.conn, horizon):
            self.start_timer(t)

    @property
    def channels(self) -> list[Channel]:
        return self._channels if self._channels is not None else load_channels()

    def start_timer(self, t: sqlite3.Row) -> None:
        tid = t["id"]
        with self.lock:
            if tid in self.running:
                return
        try:
            channel = find_channel(t["channel"], self.channels)
        except KeyError as e:
            timers.set_status(self.conn, tid, "failed", message=str(e))
            return
        rec = Recording(
            channel=channel,
            start=datetime.fromtimestamp(t["start"], self.tz),
            end=datetime.fromtimestamp(t["stop"], self.tz),
            title=" - ".join(x for x in (t["title"], t["subtitle"]) if x),
            output_dir=self.output_dir, pre_padding=self.pre, post_padding=self.post,
            container=self.container,
        )
        timers.set_status(self.conn, tid, "recording")
        th = threading.Thread(target=self._run, args=(tid, rec), name=f"timer-{tid}", daemon=True)
        with self.lock:
            self.running[tid] = (rec, th)
        log.info("Timer %d: %s %s", tid, channel.name, rec.basename)
        th.start()

    def _run(self, tid: int, rec: Recording) -> None:
        try:
            result = rec.run()
        except Exception as e:
            log.exception("Timer %d fehlgeschlagen", tid)
            timers.set_status(self.conn, tid, "failed", message=str(e))
            return
        finally:
            with self.lock:
                self.running.pop(tid, None)

        out = str(result.output) if result.output else None
        current = timers.status_of(self.conn, tid)
        if self.shutdown.is_set() and current == "recording" and time.time() < rec.record_until.timestamp():
            # Dienst wird beendet: beim nächsten Start den Rest aufnehmen
            timers.set_status(self.conn, tid, "scheduled", output=out, message="unterbrochen, wird fortgesetzt")
        elif current == "cancelled":
            timers.set_status(self.conn, tid, "cancelled", output=out)
        elif result.ok:
            timers.set_status(self.conn, tid, "done", output=out, message=result.message or None)
        else:
            timers.set_status(self.conn, tid, "failed", message=result.message)
        log.info("Timer %d beendet: %s %s", tid, timers.status_of(self.conn, tid), out or result.message)


def from_env(conn: sqlite3.Connection) -> Scheduler:
    return Scheduler(
        conn,
        output_dir=Path(os.environ.get("TVREC_OUTPUT", "recordings")),
        pre=timedelta(minutes=float(os.environ.get("TVREC_PRE", 2))),
        post=timedelta(minutes=float(os.environ.get("TVREC_POST", 10))),
        container=os.environ.get("TVREC_CONTAINER", "mp4"),
        tz=os.environ.get("TZ") or "Europe/Berlin",
    )
