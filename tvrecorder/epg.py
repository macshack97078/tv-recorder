"""Programmdaten (EPG) aus einer XMLTV-Quelle laden und abfragen.

Standardquelle ist epgshare01 (frei, ca. 3–4 Tage im Voraus). Jede andere
XMLTV-Datei, auch gzip-komprimiert, lässt sich über ``TVREC_EPG_URL``
einstellen. Welcher XMLTV-Kanal zu welchem Sender gehört, steht im Feld
``epg_id`` der Senderliste.
"""

from __future__ import annotations

import gzip
import io
import json
import logging
import os
import sqlite3
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from .channels import Channel, load_channels
from .db import get_meta, set_meta

log = logging.getLogger(__name__)

DEFAULT_EPG_URL = "https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz"
EPG_URL = os.environ.get("TVREC_EPG_URL", DEFAULT_EPG_URL)
REFRESH_SECONDS = int(float(os.environ.get("TVREC_EPG_REFRESH_HOURS", 6)) * 3600)
KEEP_PAST_SECONDS = 24 * 3600


@dataclass
class Programme:
    channel: str
    start: int
    stop: int
    title: str
    subtitle: str | None = None
    description: str | None = None


def parse_xmltv_time(value: str) -> int:
    """``20261219201500 +0100`` → Unix-Sekunden."""
    value = value.strip()
    if " " not in value:
        value += " +0000"
    return int(datetime.strptime(value, "%Y%m%d%H%M%S %z").timestamp())


def fetch(url: str = EPG_URL, timeout: float = 120) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "tv-recorder/0.2 (+https://github.com/macshack97078/tv-recorder)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data


def parse(data: bytes, channels: list[Channel], seen_ids: list[str] | None = None) -> list[Programme]:
    """Liest alle Sendungen der Sender, die eine ``epg_id`` haben.

    ``seen_ids`` sammelt auf Wunsch alle Kanal-IDs der Quelle.
    """
    targets: dict[str, list[str]] = defaultdict(list)
    for ch in channels:
        if ch.epg_id:
            targets[ch.epg_id].append(ch.id)

    result: list[Programme] = []
    for _event, el in ET.iterparse(io.BytesIO(data), events=("end",)):
        if el.tag != "programme":
            if el.tag == "channel":
                if seen_ids is not None and el.get("id"):
                    seen_ids.append(el.get("id"))
                el.clear()
            continue
        ours = targets.get(el.get("channel", ""))
        if ours:
            try:
                start = parse_xmltv_time(el.get("start", ""))
                stop = parse_xmltv_time(el.get("stop", "")) if el.get("stop") else start
            except ValueError:
                el.clear()
                continue
            title = (el.findtext("title") or "").strip()
            sub = (el.findtext("sub-title") or "").strip() or None
            if sub and sub.lower() in title.lower():
                sub = None  # manche Quellen wiederholen den Titel als Untertitel
            desc = (el.findtext("desc") or "").replace("\\n", "\n").strip() or None
            if title and stop > start:
                for cid in ours:
                    result.append(Programme(cid, start, stop, title, sub, desc))
        el.clear()
    return result


def store(conn: sqlite3.Connection, programmes: list[Programme]) -> int:
    """Ersetzt pro Sender alle Sendungen ab der frühesten neuen Startzeit."""
    by_channel: dict[str, list[Programme]] = defaultdict(list)
    for p in programmes:
        by_channel[p.channel].append(p)
    with conn:
        conn.execute("BEGIN")
        for cid, items in by_channel.items():
            first = min(p.start for p in items)
            conn.execute("DELETE FROM programmes WHERE channel=? AND start>=?", (cid, first))
            conn.executemany(
                "INSERT OR REPLACE INTO programmes(channel,start,stop,title,subtitle,description) VALUES(?,?,?,?,?,?)",
                [(p.channel, p.start, p.stop, p.title, p.subtitle, p.description) for p in items])
        conn.execute("DELETE FROM programmes WHERE stop<?", (int(time.time()) - KEEP_PAST_SECONDS,))
    return len(programmes)


def update(conn: sqlite3.Connection, url: str = EPG_URL, channels: list[Channel] | None = None) -> int:
    channels = channels if channels is not None else load_channels()
    log.info("Lade EPG von %s", url)
    ids: list[str] = []
    count = store(conn, parse(fetch(url), channels, ids))
    set_meta(conn, "epg_updated", str(int(time.time())))
    if ids:  # zum Zuordnen von Sendern aus dem Senderverzeichnis
        set_meta(conn, "epg_channel_ids", json.dumps(ids))
    log.info("EPG aktualisiert: %d Sendungen", count)
    return count


def needs_update(conn: sqlite3.Connection) -> bool:
    last = get_meta(conn, "epg_updated")
    return not last or time.time() - int(last) > REFRESH_SECONDS


# -- Abfragen --------------------------------------------------------------

def query(conn: sqlite3.Connection, *, channel: str | None = None, start: int | None = None,
          end: int | None = None, text: str | None = None, limit: int = 500) -> list[sqlite3.Row]:
    sql = "SELECT * FROM programmes WHERE 1=1"
    args: list = []
    if channel:
        sql += " AND channel=?"
        args.append(channel)
    if start is not None:
        sql += " AND stop>?"
        args.append(start)
    if end is not None:
        sql += " AND start<?"
        args.append(end)
    if text:
        sql += " AND (title LIKE ? OR subtitle LIKE ?)"
        args += [f"%{text}%"] * 2
    sql += " ORDER BY start, channel LIMIT ?"
    args.append(limit)
    return conn.execute(sql, args).fetchall()


def get(conn: sqlite3.Connection, programme_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM programmes WHERE id=?", (programme_id,)).fetchone()
