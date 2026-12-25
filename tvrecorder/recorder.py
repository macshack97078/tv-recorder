"""Nimmt einen HLS-Livestream für ein Zeitfenster mit ffmpeg auf.

Ablauf einer Aufnahme:

1. bis ``start - vorlauf`` warten,
2. den Stream mit ``ffmpeg -c copy`` als MPEG-TS mitschneiden (TS bleibt auch
   bei einem Absturz lesbar),
3. bricht der Stream vor dem Ende ab, nach kurzer Pause mit einer neuen
   Teildatei weitermachen (die Stream-URL wird dabei neu ermittelt),
4. bei ``ende + nachlauf`` stoppen und alle Teile verlustfrei zu einer MP4
   zusammenfügen.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .channels import Channel, NoSourceError, stream_sources, tuner_sources

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"


@dataclass
class RecordingResult:
    ok: bool
    output: Path | None
    parts: int
    seconds: float
    message: str = ""


@dataclass
class Recording:
    channel: Channel
    start: datetime            # zeitzonenbewusst
    end: datetime              # zeitzonenbewusst
    title: str = ""
    output_dir: Path = Path("recordings")
    pre_padding: timedelta = timedelta(minutes=2)
    post_padding: timedelta = timedelta(minutes=10)
    container: str = "mp4"     # "mp4" oder "ts"
    retry_delay: float = 5.0
    ffmpeg: str = "ffmpeg"
    stop_event: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("start und end müssen eine Zeitzone haben")
        if self.end <= self.start:
            raise ValueError("Ende liegt vor dem Start")
        self.output_dir = Path(self.output_dir)

    # -- Zeiten ------------------------------------------------------------
    @property
    def record_from(self) -> datetime:
        return self.start - self.pre_padding

    @property
    def record_until(self) -> datetime:
        return self.end + self.post_padding

    def _now(self) -> datetime:
        return datetime.now(self.start.tzinfo)

    # -- Dateinamen --------------------------------------------------------
    @property
    def basename(self) -> str:
        stamp = self.start.strftime("%Y-%m-%d %H%M")
        name = f"{stamp} {self.channel.name}"
        if self.title:
            name += f" - {self.title}"
        return sanitize_filename(name)

    def _part_path(self, n: int) -> Path:
        return self.output_dir / ".parts" / f"{self.basename}.part{n:02d}.ts"

    # -- Ablauf ------------------------------------------------------------
    def stop(self) -> None:
        """Beendet eine laufende oder wartende Aufnahme vorzeitig (Teile werden behalten)."""
        self.stop_event.set()

    def run(self) -> RecordingResult:
        wait = (self.record_from - self._now()).total_seconds()
        if wait > 0:
            log.info("Warte %.0f s bis %s (%s)", wait, self.record_from.isoformat(timespec="seconds"), self.basename)
            if self.stop_event.wait(wait):
                return RecordingResult(False, None, 0, 0, "vor dem Start abgebrochen")

        if self._now() >= self.record_until:
            return RecordingResult(False, None, 0, 0, "Sendung ist bereits vorbei")

        (self.output_dir / ".parts").mkdir(parents=True, exist_ok=True)
        parts: list[Path] = []
        failures = 0  # Versuche ohne Daten, wählt die nächste Adresse
        began = self._now()

        while not self.stop_event.is_set():
            remaining = (self.record_until - self._now()).total_seconds()
            if remaining < 2:
                break
            part = self._part_path(len(parts) + 1)
            try:
                sources = stream_sources(self.channel)
            except NoSourceError as exc:
                if self.channel.resolver == "tuner" and not self.channel.url and not tuner_sources():
                    log.error("%s", exc)  # ohne jede Quelle hilft auch Warten nicht
                    return RecordingResult(False, None, 0, 0, str(exc))
                log.warning("%s", exc)
                sources = []
            except Exception as exc:  # z. B. Empfänger gerade nicht erreichbar
                log.warning("Stream-Adresse für %s nicht ermittelt: %s", self.channel.name, exc)
                sources = []
            rc = None
            if sources:
                # Kam beim letzten Versuch nichts an, ist die nächste Adresse dran
                url = sources[failures % len(sources)]
                if len(sources) > 1:
                    log.info("Adresse %d von %d", failures % len(sources) + 1, len(sources))
                log.info("Aufnahme %s → %s (%.0f s)", self.channel.name, part.name, remaining)
                rc = self._run_ffmpeg(url, part, remaining)
            if part.exists() and part.stat().st_size > 0:
                parts.append(part)
            else:
                failures += 1
                part.unlink(missing_ok=True)
            remaining = (self.record_until - self._now()).total_seconds()
            if remaining >= 2 and not self.stop_event.is_set():
                log.warning("ffmpeg endete vorzeitig (Code %s), neuer Versuch in %.0f s", rc, self.retry_delay)
                self.stop_event.wait(self.retry_delay)

        seconds = (self._now() - began).total_seconds()
        if not parts:
            return RecordingResult(False, None, 0, seconds, "keine Daten empfangen")

        output = self._finalize(parts)
        return RecordingResult(True, output, len(parts), seconds,
                               "vorzeitig gestoppt" if self.stop_event.is_set() else "")

    def _run_ffmpeg(self, url: str, part: Path, seconds: float) -> int:
        cmd = [self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "warning"]
        if url.lower().startswith(("http://", "https://")):
            cmd += ["-user_agent", USER_AGENT,
                    "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "20"]
        elif url.lower().startswith("rtsp://"):
            # SAT>IP und FRITZ!Box liefern per RTSP; Zeitlimit, damit ein Abbruch auffällt
            cmd += ["-timeout", "10000000"]
        cmd += [
            "-i", url,
            "-t", f"{seconds:.1f}",
            # Standardauswahl: beste Video- und Tonspur; Untertitel/Daten weglassen
            "-c", "copy", "-sn", "-dn",
            "-f", "mpegts", "-y", str(part),
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        stderr_lines: list[str] = []

        def pump() -> None:
            assert proc.stderr
            for line in proc.stderr:
                stderr_lines.append(line.rstrip())
                del stderr_lines[:-50]

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        while proc.poll() is None:
            if self.stop_event.wait(1):
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        reader.join(2)
        if proc.returncode not in (0, None) and stderr_lines:
            log.warning("ffmpeg: %s", " | ".join(stderr_lines[-5:]))
        return proc.returncode

    def _finalize(self, parts: list[Path]) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        target = unique_path(self.output_dir / f"{self.basename}.{self.container}")
        if self.container == "ts" and len(parts) == 1:
            shutil.move(parts[0], target)
            return target

        # TS-Teile lassen sich per concat-Protokoll aneinanderhängen und ohne
        # Neukodierung in den Zielcontainer umpacken.
        src = "concat:" + "|".join(str(p) for p in parts)
        cmd = [self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
               "-fflags", "+genpts", "-i", src, "-map", "0", "-c", "copy"]
        if self.container == "mp4":
            cmd += ["-bsf:a", "aac_adtstoasc", "-movflags", "+faststart"]
        cmd += ["-y", str(target)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0 or not target.exists():
            log.error("Zusammenfügen fehlgeschlagen, Teile bleiben erhalten: %s", res.stderr.strip()[-500:])
            target.unlink(missing_ok=True)
            # Notlösung: Teile byteweise zu einer TS-Datei verbinden
            target = unique_path(self.output_dir / f"{self.basename}.ts")
            with target.open("wb") as out:
                for p in parts:
                    with p.open("rb") as f:
                        shutil.copyfileobj(f, out)
        for p in parts:
            p.unlink(missing_ok=True)
        return target


def sanitize_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name)
    return re.sub(r"\s+", " ", name).strip(" .")[:180]


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 1000):
        candidate = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(path)
