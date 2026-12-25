"""Kommandozeile: ``tvrec channels`` und ``tvrec record``."""

from __future__ import annotations

import argparse
import logging
import os
import re
import signal
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import db, epg, timers
from .channels import (NoSourceError, find_channel, load_channels, match_tuner, stream_url,
                       tuner_playlist, tuner_sources)
from .recorder import Recording

DEFAULT_TZ = os.environ.get("TZ") or "Europe/Berlin"


def parse_duration(text: str) -> timedelta:
    """``90``, ``90m``, ``1h30m``, ``45s`` → timedelta (reine Zahl = Minuten)."""
    text = text.strip().lower()
    if text.isdigit():
        return timedelta(minutes=int(text))
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", text)
    if not m or not any(m.groups()):
        raise argparse.ArgumentTypeError(f"Ungültige Dauer: {text}")
    h, mi, s = (int(g or 0) for g in m.groups())
    return timedelta(hours=h, minutes=mi, seconds=s)


def parse_time(text: str, tz: ZoneInfo, now: datetime) -> tuple[datetime, bool]:
    """Liefert (Zeitpunkt, nur_uhrzeit). Akzeptiert ``now``, ``HH:MM`` oder ISO-Datum."""
    if text == "now":
        return now, False
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if m:
        t = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
        return t, True
    dt = datetime.fromisoformat(text)
    return (dt if dt.tzinfo else dt.replace(tzinfo=tz)), False


def resolve_window(start_s: str, end_s: str | None, duration: timedelta | None,
                   tz: ZoneInfo, now: datetime | None = None) -> tuple[datetime, datetime]:
    now = now or datetime.now(tz)
    start, start_clock = parse_time(start_s, tz, now)
    if end_s:
        end, end_clock = parse_time(end_s, tz, now)
        if end_clock and end <= start:
            end += timedelta(days=1)  # z. B. 23:30 bis 01:00
    elif duration:
        end, end_clock = start + duration, False
    else:
        raise SystemExit("Bitte --end oder --duration angeben.")
    if start_clock and end <= now:
        start += timedelta(days=1)  # Uhrzeit heute schon vorbei → morgen
        end += timedelta(days=1)
    return start, end


def cmd_channels(args: argparse.Namespace) -> int:
    channels = load_channels(args.channels)
    playlist, problem = None, ""
    if any(ch.resolver == "tuner" for ch in channels) and tuner_sources():
        try:
            playlist = tuner_playlist()
        except Exception as exc:
            problem = f"Empfänger nicht erreichbar: {exc}"
    for ch in channels:
        extra = ""
        if ch.origin:
            extra = f"  (aus dem Senderverzeichnis: {ch.origin}, ungeprüft)"
        elif ch.resolver == "zdf":
            extra = "  (URL über ZDF-API)"
        elif ch.resolver == "tuner" and not ch.url:
            if playlist is None:
                extra = "  (Empfänger)"
            else:
                extra = "  (Empfänger: gefunden)" if match_tuner(ch, playlist) else "  (Empfänger: nicht gefunden)"
        print(f"{ch.id:<20} {ch.name}{extra}")
    if any(ch.resolver == "tuner" and not ch.url for ch in channels) and not tuner_sources():
        print("\nPrivatsender brauchen eine Quelle: TVREC_TUNER_M3U für den eigenen Empfänger setzen "
              "oder Sender mit 'tvrec directory' aus dem Senderverzeichnis übernehmen (siehe README).")
    if problem:
        print("\n" + problem)
    return 0


def cmd_url(args: argparse.Namespace) -> int:
    try:
        print(stream_url(find_channel(args.channel, load_channels(args.channels))))
    except NoSourceError as exc:
        raise SystemExit(str(exc))
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    tz = ZoneInfo(args.tz)
    channel = find_channel(args.channel, load_channels(args.channels))
    start, end = resolve_window(args.start, args.end, args.duration, tz)
    rec = Recording(
        channel=channel, start=start, end=end, title=args.title or "",
        output_dir=Path(args.output), container=args.container,
        pre_padding=timedelta(minutes=args.pre), post_padding=timedelta(minutes=args.post),
    )
    print(f"{channel.name}: {start:%d.%m.%Y %H:%M} – {end:%H:%M} "
          f"(Aufnahme {rec.record_from:%H:%M:%S} – {rec.record_until:%H:%M:%S})")

    def on_signal(signum, _frame):
        logging.getLogger(__name__).info("Signal %s: Aufnahme wird beendet", signum)
        rec.stop()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    result = rec.run()
    if result.ok:
        print(f"Fertig: {result.output} ({result.parts} Teil(e), {result.seconds:.0f} s) {result.message}")
        return 0
    print(f"Keine Aufnahme: {result.message}", file=sys.stderr)
    return 1


# -- EPG, Timer, Serien, Dienst ---------------------------------------------

def _tz(args) -> ZoneInfo:
    return ZoneInfo(getattr(args, "tz", None) or DEFAULT_TZ)


def _fmt(ts: int, tz: ZoneInfo, fmt: str = "%a %d.%m. %H:%M") -> str:
    days = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
    dt = datetime.fromtimestamp(ts, tz)
    return dt.strftime(fmt.replace("%a", days[dt.weekday()]))


def _channel_names(args) -> dict[str, str]:
    return {c.id: c.name for c in load_channels(args.channels)}


def _print_programmes(rows, tz, names) -> None:
    for r in rows:
        sub = f" – {r['subtitle']}" if r["subtitle"] else ""
        print(f"[{r['id']:>6}] {_fmt(r['start'], tz)}–{_fmt(r['stop'], tz, '%H:%M')}  "
              f"{names.get(r['channel'], r['channel']):<14} {r['title']}{sub}")


def cmd_epg_update(args) -> int:
    conn = db.connect(args.db)
    n = epg.update(conn, args.url or epg.EPG_URL, load_channels(args.channels))
    c, m = timers.apply_series(conn), timers.follow_epg(conn)
    print(f"{n} Sendungen geladen. Serien: {c} neue Timer, {m} verschoben.")
    return 0


def cmd_epg_show(args) -> int:
    conn, tz = db.connect(args.db), _tz(args)
    names = _channel_names(args)
    channel = find_channel(args.channel, load_channels(args.channels)).id if args.channel else None
    if args.now:
        now = int(datetime.now(tz).timestamp())
        rows = conn.execute("SELECT * FROM programmes WHERE start<=? AND stop>? ORDER BY channel", (now, now)).fetchall()
    else:
        day = datetime.fromisoformat(args.date).date() if args.date else datetime.now(tz).date()
        if args.when:
            start = datetime.combine(day, datetime.strptime(args.when, "%H:%M").time(), tz)
            end = start + timedelta(hours=3)
        else:  # Fernsehtag: 05:00 bis 05:00
            start = datetime.combine(day, datetime.min.time(), tz) + timedelta(hours=5)
            end = start + timedelta(days=1)
        rows = epg.query(conn, channel=channel, start=int(start.timestamp()), end=int(end.timestamp()))
    if channel and args.now:
        rows = [r for r in rows if r["channel"] == channel]
    if not rows:
        print("Keine Sendungen gefunden. Ist das EPG geladen? (tvrec epg update)")
    _print_programmes(rows, tz, names)
    return 0


def cmd_epg_search(args) -> int:
    conn, tz = db.connect(args.db), _tz(args)
    rows = epg.query(conn, text=args.text, start=int(datetime.now(tz).timestamp()), limit=args.limit)
    if not rows:
        print("Nichts gefunden.")
    _print_programmes(rows, tz, _channel_names(args))
    return 0


def cmd_timer_add(args) -> int:
    conn, tz = db.connect(args.db), _tz(args)
    try:
        if args.programme:
            tid = timers.add_from_programme(conn, args.programme)
        else:
            if not args.channel or not (args.end or args.duration):
                raise SystemExit("Entweder eine Sendungs-Nummer oder Sender mit --start und --end/--duration angeben.")
            ch = find_channel(args.channel, load_channels(args.channels))
            start, end = resolve_window(args.start, args.end, args.duration, tz)
            tid = timers.add(conn, ch.id, int(start.timestamp()), int(end.timestamp()), args.title or "")
    except timers.TimerError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"Timer {tid} angelegt." if tid else "Diesen Timer gibt es schon.")
    return 0


def cmd_timer_list(args) -> int:
    conn, tz = db.connect(args.db), _tz(args)
    names = _channel_names(args)
    rows = timers.list_timers(conn, include_finished=args.all)
    if not rows:
        print("Keine Timer.")
    for t in rows:
        sub = f" – {t['subtitle']}" if t["subtitle"] else ""
        flag = " (Serie)" if t["series_id"] else ""
        extra = f"  → {t['output']}" if t["output"] and args.all else ""
        msg = f"  [{t['message']}]" if t["message"] and args.all else ""
        print(f"{t['id']:>4} {t['status']:<10} {_fmt(t['start'], tz)}–{_fmt(t['stop'], tz, '%H:%M')}  "
              f"{names.get(t['channel'], t['channel']):<14} {t['title']}{sub}{flag}{extra}{msg}")
    return 0


def cmd_timer_rm(args) -> int:
    conn = db.connect(args.db)
    ok = timers.cancel(conn, args.id)
    print("Timer gelöscht." if ok else "Timer nicht gefunden.")
    return 0 if ok else 1


def cmd_series_add(args) -> int:
    conn = db.connect(args.db)
    channel = find_channel(args.channel, load_channels(args.channels)).id if args.channel else None
    sid = timers.add_series(conn, args.title, channel, "contains" if args.contains else "exact",
                            skip_repeats=args.skip_repeats)
    n = timers.apply_series(conn)
    print(f"Serie {sid} angelegt, {n} Timer aus dem aktuellen EPG geplant.")
    return 0


def cmd_series_list(args) -> int:
    conn = db.connect(args.db)
    names = _channel_names(args)
    rows = timers.list_series(conn)
    if not rows:
        print("Keine Serien.")
    for s in rows:
        where = names.get(s["channel"], s["channel"]) if s["channel"] else "alle Sender"
        how = "enthält" if s["match"] == "contains" else "genau"
        if s["skip_repeats"]:
            how += ", ohne Wiederholungen"
        print(f"{s['id']:>4} {s['title']}  ({where}, {how})")
    return 0


def cmd_series_rm(args) -> int:
    conn = db.connect(args.db)
    ok = timers.delete_series(conn, args.id, cancel_timers=not args.keep_timers)
    print("Serie gelöscht." if ok else "Serie nicht gefunden.")
    return 0 if ok else 1


def cmd_directory(args) -> int:
    from . import directory
    try:
        entries = directory.load(refresh=args.refresh)
    except Exception as exc:
        raise SystemExit(f"Senderverzeichnis nicht erreichbar: {exc}")
    shown = directory.filter_entries(entries, args.query or "", german_only=not args.all,
                                     category=args.category or "")
    print(directory.NOTICE + "\n")
    have = {c.url for c in load_channels(args.channels) if c.url}
    for e in shown:
        marks = []
        if e.url in have:
            marks.append("übernommen")
        if e.geo_blocked:
            marks.append("Geo-blockiert")
        marks += [f for f in e.flags if "geo" not in f.lower()]
        known = directory.known_channel(e)
        if known:
            marks.append(f"→ {known.name}")
        print(f"[{e.nr:>3}] {e.name}" + (f"  ({', '.join(marks)})" if marks else ""))
    print(f"\n{len(shown)} von {len(entries)} Sendern. Übernehmen: tvrec directory add NUMMER …")
    return 0


def cmd_directory_add(args) -> int:
    from . import directory
    from .channels import save_user_channel
    try:
        entries = {e.nr: e for e in directory.load()}
    except Exception as exc:
        raise SystemExit(f"Senderverzeichnis nicht erreichbar: {exc}")
    epg_ids = directory.epg_ids_from_meta(db.get_meta(db.connect(args.db), "epg_channel_ids"))
    rc = 0
    for nr in args.nr:
        e = entries.get(nr)
        if not e:
            print(f"Nummer {nr} gibt es im Verzeichnis nicht.")
            rc = 1
            continue
        ch = save_user_channel(directory.to_user_entry(e, epg_ids))
        print(f"Übernommen: {e.name} als {ch.name} ({ch.id})" + ("" if ch.epg_id else ", ohne Programmdaten"))
    print("Programmdaten für neue Sender kommen mit der nächsten EPG-Aktualisierung (tvrec epg update).")
    return rc


def cmd_directory_rm(args) -> int:
    from .channels import remove_user_channel
    ch = find_channel(args.channel, load_channels(args.channels))
    ok = remove_user_channel(ch.id)
    print(f"{ch.name} aus der eigenen Senderliste entfernt." if ok else
          f"{ch.name} wurde nicht aus dem Senderverzeichnis übernommen.")
    return 0 if ok else 1


def cmd_daemon(args) -> int:
    from . import web
    from .scheduler import from_env
    db_path = Path(args.db) if args.db else db.default_path()
    sched = from_env(db.connect(db_path))
    port = int(os.environ.get("TVREC_WEB_PORT", 8080))
    if port:
        web.serve(web.from_env(db_path), os.environ.get("TVREC_WEB_HOST", "0.0.0.0"), port)

    def on_signal(signum, _frame):
        logging.getLogger(__name__).info("Signal %s: Dienst wird beendet", signum)
        sched.shutdown.set()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    sched.run_forever()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tvrec", description="TV-Livestreams zeitgesteuert aufnehmen")
    p.add_argument("--channels", help="JSON-Datei mit zusätzlichen Sendern (oder TVREC_CHANNELS)")
    p.add_argument("--db", help="Datenbankdatei (Standard: $TVREC_DATA/tvrec.db)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("channels", help="Sender auflisten").set_defaults(func=cmd_channels)

    d = sub.add_parser("directory", help="Senderverzeichnis (iptv-org) durchsuchen und Sender übernehmen")
    dsub = d.add_subparsers(dest="dircmd", required=True)
    ds = dsub.add_parser("search", help="Verzeichnis anzeigen, optional mit Suchtext")
    ds.add_argument("query", nargs="?", help="Suchtext im Sendernamen")
    ds.add_argument("--all", action="store_true", help="auch ausländische Sender und FAST-Kanäle zeigen")
    ds.add_argument("--category", help="nur diese Kategorie, z. B. News")
    ds.add_argument("--refresh", action="store_true", help="Verzeichnis neu laden")
    ds.set_defaults(func=cmd_directory)
    da = dsub.add_parser("add", help="Sender mit diesen Nummern übernehmen")
    da.add_argument("nr", type=int, nargs="+")
    da.set_defaults(func=cmd_directory_add)
    dr = dsub.add_parser("rm", help="übernommenen Sender wieder entfernen")
    dr.add_argument("channel")
    dr.set_defaults(func=cmd_directory_rm)

    u = sub.add_parser("url", help="aktuelle Stream-URL eines Senders ausgeben")
    u.add_argument("channel")
    u.set_defaults(func=cmd_url)

    r = sub.add_parser("record", help="eine Sendung aufnehmen")
    r.add_argument("channel", help="Sendername oder -kennung, z. B. 'ZDF' oder 'das-erste'")
    r.add_argument("--start", default="now", help="'now', 'HH:MM' oder ISO-Zeit (Standard: now)")
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--end", help="'HH:MM' oder ISO-Zeit")
    g.add_argument("--duration", type=parse_duration, help="z. B. 90m, 1h30m, 45s")
    r.add_argument("--title", help="Titel für den Dateinamen")
    r.add_argument("--pre", type=float, default=float(os.environ.get("TVREC_PRE", 2)), help="Vorlauf in Minuten (Standard 2)")
    r.add_argument("--post", type=float, default=float(os.environ.get("TVREC_POST", 10)), help="Nachlauf in Minuten (Standard 10)")
    r.add_argument("-o", "--output", default=os.environ.get("TVREC_OUTPUT", "recordings"), help="Zielordner")
    r.add_argument("--container", choices=("mp4", "ts"), default=os.environ.get("TVREC_CONTAINER", "mp4"))
    r.add_argument("--tz", default=DEFAULT_TZ, help=f"Zeitzone (Standard {DEFAULT_TZ})")
    r.set_defaults(func=cmd_record)

    # EPG
    e = sub.add_parser("epg", help="Programmdaten").add_subparsers(dest="epgcmd", required=True)
    eu = e.add_parser("update", help="EPG jetzt laden")
    eu.add_argument("--url", help=f"XMLTV-Quelle (Standard {epg.DEFAULT_EPG_URL})")
    eu.set_defaults(func=cmd_epg_update)
    es = e.add_parser("show", help="Programm anzeigen")
    es.add_argument("channel", nargs="?", help="nur dieser Sender")
    es.add_argument("--date", help="Tag (JJJJ-MM-TT), Standard heute")
    es.add_argument("--at", dest="when", help="ab Uhrzeit HH:MM, 3 Stunden")
    es.add_argument("--now", action="store_true", help="was läuft gerade")
    es.add_argument("--tz", default=DEFAULT_TZ)
    es.set_defaults(func=cmd_epg_show)
    ef = e.add_parser("search", help="Sendung suchen")
    ef.add_argument("text")
    ef.add_argument("--limit", type=int, default=50)
    ef.add_argument("--tz", default=DEFAULT_TZ)
    ef.set_defaults(func=cmd_epg_search)

    # Timer
    t = sub.add_parser("timer", help="Aufnahmen planen").add_subparsers(dest="timercmd", required=True)
    ta = t.add_parser("add", help="Timer anlegen: Sendungs-Nummer aus 'epg show/search' oder Sender + Zeit")
    ta.add_argument("programme", nargs="?", type=int, help="Nummer der Sendung in eckigen Klammern")
    ta.add_argument("--channel")
    ta.add_argument("--start", default="now")
    ta.add_argument("--end")
    ta.add_argument("--duration", type=parse_duration)
    ta.add_argument("--title")
    ta.add_argument("--tz", default=DEFAULT_TZ)
    ta.set_defaults(func=cmd_timer_add)
    tl = t.add_parser("list", help="Timer anzeigen")
    tl.add_argument("-a", "--all", action="store_true", help="auch fertige und abgebrochene")
    tl.add_argument("--tz", default=DEFAULT_TZ)
    tl.set_defaults(func=cmd_timer_list)
    tr = t.add_parser("rm", help="Timer löschen (laufende Aufnahme wird beendet)")
    tr.add_argument("id", type=int)
    tr.set_defaults(func=cmd_timer_rm)

    # Serien
    s = sub.add_parser("series", help="Serien-Timer").add_subparsers(dest="seriescmd", required=True)
    sa = s.add_parser("add", help="jede Ausstrahlung einer Sendung aufnehmen")
    sa.add_argument("title")
    sa.add_argument("--channel", help="nur auf diesem Sender")
    sa.add_argument("--contains", action="store_true", help="Titel muss den Text nur enthalten")
    sa.add_argument("--skip-repeats", action="store_true",
                    help="Wiederholungen (gleicher Titel und Untertitel) nicht nochmal aufnehmen")
    sa.set_defaults(func=cmd_series_add)
    s.add_parser("list", help="Serien anzeigen").set_defaults(func=cmd_series_list)
    sr = s.add_parser("rm", help="Serie löschen")
    sr.add_argument("id", type=int)
    sr.add_argument("--keep-timers", action="store_true", help="schon geplante Timer behalten")
    sr.set_defaults(func=cmd_series_rm)

    sub.add_parser("daemon", help="Dienst: EPG aktuell halten und Timer ausführen").set_defaults(func=cmd_daemon)
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # "tvrec epg show | head" ohne Fehlermeldung
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    try:
        return args.func(args)
    except KeyError as e:
        print(e.args[0], file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
