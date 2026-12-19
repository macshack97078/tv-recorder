"""Timer und Serien-Regeln."""

from __future__ import annotations

import sqlite3
import time

from . import epg

# Wie weit eine Sendung im EPG verschoben sein darf, damit ein Timer ihr noch folgt
FOLLOW_WINDOW = 45 * 60


class TimerError(Exception):
    pass


def add(conn: sqlite3.Connection, channel: str, start: int, stop: int, title: str = "",
        subtitle: str | None = None, *, series_id: int | None = None, from_epg: bool = False) -> int | None:
    """Legt einen Timer an. Gibt None zurück, wenn es ihn schon gibt."""
    if stop <= start:
        raise TimerError("Ende liegt vor dem Start")
    if stop <= time.time():
        raise TimerError("Die Sendung ist bereits vorbei")
    cur = conn.execute(
        "INSERT OR IGNORE INTO timers(channel,start,stop,title,subtitle,series_id,from_epg) VALUES(?,?,?,?,?,?,?)",
        (channel, start, stop, title, subtitle, series_id, int(from_epg)))
    return cur.lastrowid if cur.rowcount else None


def add_from_programme(conn: sqlite3.Connection, programme_id: int, series_id: int | None = None) -> int | None:
    p = epg.get(conn, programme_id)
    if not p:
        raise TimerError(f"Sendung {programme_id} nicht im EPG gefunden")
    return add(conn, p["channel"], p["start"], p["stop"], p["title"], p["subtitle"],
               series_id=series_id, from_epg=True)


def cancel(conn: sqlite3.Connection, timer_id: int) -> bool:
    """Löscht einen geplanten Timer bzw. markiert einen laufenden zum Abbruch."""
    row = conn.execute("SELECT status FROM timers WHERE id=?", (timer_id,)).fetchone()
    if not row:
        return False
    if row["status"] == "scheduled":
        conn.execute("UPDATE timers SET status='cancelled' WHERE id=?", (timer_id,))
    elif row["status"] == "recording":
        conn.execute("UPDATE timers SET status='cancelled', message='abgebrochen' WHERE id=?", (timer_id,))
    else:
        conn.execute("DELETE FROM timers WHERE id=?", (timer_id,))
    return True


def list_timers(conn: sqlite3.Connection, include_finished: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM timers"
    if not include_finished:
        sql += " WHERE status IN ('scheduled','recording')"
    return conn.execute(sql + " ORDER BY start").fetchall()


def due(conn: sqlite3.Connection, before: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM timers WHERE status='scheduled' AND start<=? ORDER BY start",
                        (before,)).fetchall()


def set_status(conn: sqlite3.Connection, timer_id: int, status: str, *, output: str | None = None,
               message: str | None = None) -> None:
    conn.execute("UPDATE timers SET status=?, output=COALESCE(?, output), message=COALESCE(?, message) WHERE id=?",
                 (status, output, message, timer_id))


def status_of(conn: sqlite3.Connection, timer_id: int) -> str | None:
    row = conn.execute("SELECT status FROM timers WHERE id=?", (timer_id,)).fetchone()
    return row["status"] if row else None


# -- Serien ---------------------------------------------------------------

def add_series(conn: sqlite3.Connection, title: str, channel: str | None = None, match: str = "exact",
               skip_repeats: bool = False) -> int:
    if match not in ("exact", "contains"):
        raise TimerError("match muss 'exact' oder 'contains' sein")
    cur = conn.execute("INSERT INTO series(title, channel, match, skip_repeats) VALUES(?,?,?,?)",
                       (title.strip(), channel, match, int(skip_repeats)))
    return cur.lastrowid


def delete_series(conn: sqlite3.Connection, series_id: int, *, cancel_timers: bool = True) -> bool:
    if cancel_timers:
        conn.execute("UPDATE timers SET status='cancelled' WHERE series_id=? AND status='scheduled'", (series_id,))
    return conn.execute("DELETE FROM series WHERE id=?", (series_id,)).rowcount > 0


def list_series(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM series ORDER BY title").fetchall()


def series_matches(conn: sqlite3.Connection, s: sqlite3.Row, after: int) -> list[sqlite3.Row]:
    if s["match"] == "contains":
        cond, arg = "title LIKE ?", f"%{s['title']}%"
    else:
        # "Tatort" passt auch auf "Tatort: Stille Nacht" und "Tatort - Teil 2"
        cond = "(title = ? COLLATE NOCASE OR title LIKE ? OR title LIKE ?)"
        arg = None
    sql = f"SELECT * FROM programmes WHERE {cond} AND start>=?"
    args: list = [arg] if arg is not None else [s["title"], f"{s['title']}:%", f"{s['title']} -%"]
    args.append(after)
    if s["channel"]:
        sql += " AND channel=?"
        args.append(s["channel"])
    return conn.execute(sql + " ORDER BY start", args).fetchall()


def apply_series(conn: sqlite3.Connection, now: int | None = None) -> int:
    """Legt für alle aktiven Serien Timer für kommende Sendungen an."""
    now = int(now or time.time())
    created = 0
    for s in conn.execute("SELECT * FROM series WHERE active=1").fetchall():
        for p in series_matches(conn, s, now):
            if s["skip_repeats"] and conn.execute(
                    "SELECT 1 FROM timers WHERE series_id=? AND title=? AND COALESCE(subtitle,'')=? "
                    "AND status IN ('scheduled','recording','done') AND NOT (channel=? AND start=?)",
                    (s["id"], p["title"], p["subtitle"] or "", p["channel"], p["start"])).fetchone():
                continue  # diese Folge ist schon geplant oder aufgenommen
            # nicht neu anlegen, was der Nutzer abgebrochen hat (gleicher Sender + Start)
            if add(conn, p["channel"], p["start"], p["stop"], p["title"], p["subtitle"],
                   series_id=s["id"], from_epg=True):
                created += 1
    return created


def follow_epg(conn: sqlite3.Connection, now: int | None = None) -> int:
    """Passt geplante EPG-Timer an, wenn sich die Sendezeit verschoben hat."""
    now = int(now or time.time())
    moved = 0
    rows = conn.execute("SELECT * FROM timers WHERE status='scheduled' AND from_epg=1 AND start>?", (now,)).fetchall()
    for t in rows:
        p = conn.execute(
            "SELECT * FROM programmes WHERE channel=? AND title=? COLLATE NOCASE AND ABS(start-?)<=? "
            "ORDER BY ABS(start-?) LIMIT 1",
            (t["channel"], t["title"], t["start"], FOLLOW_WINDOW, t["start"])).fetchone()
        if p and (p["start"], p["stop"]) != (t["start"], t["stop"]):
            clash = conn.execute("SELECT 1 FROM timers WHERE channel=? AND start=? AND id<>?",
                                 (t["channel"], p["start"], t["id"])).fetchone()
            if not clash:
                conn.execute("UPDATE timers SET start=?, stop=? WHERE id=?", (p["start"], p["stop"], t["id"]))
                moved += 1
    return moved
