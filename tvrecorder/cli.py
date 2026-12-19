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

from .channels import find_channel, load_channels, stream_url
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
    for ch in load_channels(args.channels):
        extra = f"  (URL über {ch.resolver}-API)" if ch.resolver else ""
        print(f"{ch.id:<20} {ch.name}{extra}")
    return 0


def cmd_url(args: argparse.Namespace) -> int:
    print(stream_url(find_channel(args.channel, load_channels(args.channels))))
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tvrec", description="TV-Livestreams zeitgesteuert aufnehmen")
    p.add_argument("--channels", help="JSON-Datei mit zusätzlichen Sendern (oder TVREC_CHANNELS)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("channels", help="Sender auflisten").set_defaults(func=cmd_channels)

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
    return p


def main(argv: list[str] | None = None) -> int:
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
