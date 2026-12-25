"""Weboberfläche und JSON-API (nur Standardbibliothek).

Läuft im Dienst (``tvrec daemon``) auf Port 8080. Optionaler Passwortschutz
über ``TVREC_WEB_PASSWORD`` (HTTP Basic Auth, Benutzername beliebig).

API (alle Zeiten Unix-Sekunden):

    GET    /api/status
    GET    /api/channels
    DELETE /api/channels/<id>     übernommenen Sender entfernen
    GET    /api/directory[?refresh=1]   Senderverzeichnis (iptv-org), nur auf Anforderung geladen
    POST   /api/directory/add     {"nrs": [1, 2]}
    GET    /api/epg?start=&end=[&channel=]
    GET    /api/search?q=
    POST   /api/epg/update
    GET    /api/timers[?all=1]
    POST   /api/timers            {"programme_id": 1}  oder  {"channel","start","stop","title"}
    DELETE /api/timers/<id>
    GET    /api/series
    POST   /api/series            {"title","channel"?,"contains"?,"skip_repeats"?}
    DELETE /api/series/<id>
    GET    /api/recordings
    DELETE /api/recordings/<pfad>
    GET    /recordings/<pfad>     Datei (mit Range-Unterstützung zum Abspielen)
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import mimetypes
import os
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path

from . import __version__, db, epg, timers
from . import directory
from .channels import Channel, has_source, load_channels, remove_user_channel, save_user_channel

log = logging.getLogger(__name__)

VIDEO_EXT = {".mp4", ".ts", ".mkv"}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _row(r) -> dict:
    return dict(r) if r is not None else None


class App:
    def __init__(self, db_path: Path, output_dir: Path, channels: list[Channel] | None = None,
                 password: str | None = None, epg_url: str = epg.EPG_URL) -> None:
        self.db_path = db_path
        self.output_dir = Path(output_dir)
        self._channels = channels  # None: bei jedem Zugriff neu lesen (übernommene Sender)
        self.password = password
        self.epg_url = epg_url
        self._epg_lock = threading.Lock()
        self.index_html = resources.files("tvrecorder").joinpath("static/index.html").read_bytes()

    @property
    def channels(self) -> list[Channel]:
        return self._channels if self._channels is not None else load_channels()

    def conn(self):
        return db.connect(self.db_path)

    # -- Endpunkte ---------------------------------------------------------
    def status(self, q, body):
        c = self.conn()
        last = db.get_meta(c, "epg_updated")
        rng = c.execute("SELECT MIN(start) a, MAX(stop) b, COUNT(*) n FROM programmes").fetchone()
        running = c.execute("SELECT COUNT(*) FROM timers WHERE status='recording'").fetchone()[0]
        return {"version": __version__, "epg_updated": int(last) if last else None,
                "epg_from": rng["a"], "epg_until": rng["b"], "programmes": rng["n"],
                "recording": running, "now": int(time.time())}

    def channels_(self, q, body):
        return [{"id": c.id, "name": c.name, "has_epg": bool(c.epg_id), "url": c.url or None,
                 "origin": c.origin, "private": c.resolver == "tuner", "ready": has_source(c)}
                for c in self.channels]

    def channels_delete(self, q, body, cid):
        if not remove_user_channel(cid):
            raise ApiError(404, "Dieser Sender wurde nicht aus dem Senderverzeichnis übernommen")
        return {"ok": True}

    def directory_list(self, q, body):
        try:
            entries = directory.load(refresh=q.get("refresh") == "1")
        except Exception as e:
            raise ApiError(502, f"Senderverzeichnis nicht erreichbar: {e}")
        have = {c.url for c in self.channels if c.url}
        out = []
        for e in entries:
            d = e.as_dict()
            known = directory.known_channel(e)
            d["known"] = known.name if known else None
            d["added"] = e.url in have
            out.append(d)
        return {"notice": directory.NOTICE, "source": directory.SOURCE_NAME, "channels": out}

    def directory_add(self, q, body):
        try:
            nrs = {int(n) for n in body.get("nrs") or []}
        except (TypeError, ValueError):
            raise ApiError(400, "Ungültige Angaben")
        if not nrs:
            raise ApiError(400, "Keine Sender gewählt")
        try:
            entries = {e.nr: e for e in directory.load()}
        except Exception as e:
            raise ApiError(502, f"Senderverzeichnis nicht erreichbar: {e}")
        epg_ids = directory.epg_ids_from_meta(db.get_meta(self.conn(), "epg_channel_ids"))
        added, new_epg = [], False
        for n in sorted(nrs):
            if n not in entries:
                continue
            known = directory.known_channel(entries[n])
            ch = save_user_channel(directory.to_user_entry(entries[n], epg_ids))
            added.append({"id": ch.id, "name": ch.name, "has_epg": bool(ch.epg_id)})
            new_epg = new_epg or (ch.epg_id is not None and known is None)
        if new_epg:  # Programmdaten der neuen Sender gleich nachladen
            threading.Thread(target=self._epg_background, daemon=True).start()
        return {"added": added}

    def _epg_background(self) -> None:
        try:
            self.epg_update({}, {})
        except ApiError as e:
            log.info("EPG nach Übernahme nicht aktualisiert: %s", e)

    def _with_timers(self, c, rows):
        out = []
        tmap = {(t["channel"], t["start"]): t for t in c.execute(
            "SELECT id, channel, start, status, series_id FROM timers WHERE status IN ('scheduled','recording','done')")}
        for r in rows:
            d = dict(r)
            t = tmap.get((r["channel"], r["start"]))
            d["timer"] = {"id": t["id"], "status": t["status"], "series": bool(t["series_id"])} if t else None
            out.append(d)
        return out

    def epg_(self, q, body):
        now = int(time.time())
        start = int(q.get("start", now - 3600))
        end = int(q.get("end", start + 6 * 3600))
        if end - start > 2 * 86400:
            raise ApiError(400, "Zeitraum zu groß (max. 2 Tage)")
        c = self.conn()
        rows = epg.query(c, channel=q.get("channel"), start=start, end=end, limit=20000)
        return self._with_timers(c, rows)

    def search(self, q, body):
        text = (q.get("q") or "").strip()
        if len(text) < 2:
            return []
        c = self.conn()
        rows = epg.query(c, text=text, start=int(time.time()), limit=200)
        return self._with_timers(c, rows)

    def epg_update(self, q, body):
        if not self._epg_lock.acquire(blocking=False):
            raise ApiError(409, "EPG wird bereits aktualisiert")
        try:
            c = self.conn()
            n = epg.update(c, self.epg_url, self.channels)
            return {"programmes": n, "series_timers": timers.apply_series(c), "moved": timers.follow_epg(c)}
        except OSError as e:
            raise ApiError(502, f"EPG-Quelle nicht erreichbar: {e}")
        finally:
            self._epg_lock.release()

    def timers_list(self, q, body):
        return [_row(r) for r in timers.list_timers(self.conn(), include_finished=q.get("all") == "1")]

    def timers_add(self, q, body):
        c = self.conn()
        try:
            if body.get("programme_id"):
                tid = timers.add_from_programme(c, int(body["programme_id"]))
            else:
                ch = body.get("channel")
                if ch not in {x.id for x in self.channels}:
                    raise ApiError(400, "Unbekannter Sender")
                tid = timers.add(c, ch, int(body["start"]), int(body["stop"]), str(body.get("title") or ""))
        except (KeyError, ValueError, TypeError):
            raise ApiError(400, "Ungültige Angaben")
        except timers.TimerError as e:
            raise ApiError(400, str(e))
        if not tid:
            raise ApiError(409, "Diesen Timer gibt es schon")
        return _row(c.execute("SELECT * FROM timers WHERE id=?", (tid,)).fetchone())

    def timers_delete(self, q, body, tid):
        if not timers.cancel(self.conn(), int(tid)):
            raise ApiError(404, "Timer nicht gefunden")
        return {"ok": True}

    def series_list(self, q, body):
        c = self.conn()
        out = []
        for s in timers.list_series(c):
            d = dict(s)
            d["upcoming"] = c.execute("SELECT COUNT(*) FROM timers WHERE series_id=? AND status='scheduled'",
                                      (s["id"],)).fetchone()[0]
            out.append(d)
        return out

    def series_add(self, q, body):
        title = str(body.get("title") or "").strip()
        if not title:
            raise ApiError(400, "Titel fehlt")
        ch = body.get("channel") or None
        if ch and ch not in {x.id for x in self.channels}:
            raise ApiError(400, "Unbekannter Sender")
        c = self.conn()
        sid = timers.add_series(c, title, ch, "contains" if body.get("contains") else "exact",
                                skip_repeats=bool(body.get("skip_repeats")))
        return {"id": sid, "timers": timers.apply_series(c)}

    def series_delete(self, q, body, sid):
        if not timers.delete_series(self.conn(), int(sid), cancel_timers=q.get("keep_timers") != "1"):
            raise ApiError(404, "Serie nicht gefunden")
        return {"ok": True}

    def recordings(self, q, body):
        out = []
        if self.output_dir.is_dir():
            for p in self.output_dir.rglob("*"):
                if p.is_file() and p.suffix.lower() in VIDEO_EXT and ".parts" not in p.parts:
                    st = p.stat()
                    out.append({"path": p.relative_to(self.output_dir).as_posix(), "name": p.stem,
                                "size": st.st_size, "mtime": int(st.st_mtime)})
        out.sort(key=lambda x: x["mtime"], reverse=True)
        return out

    def safe_path(self, rel: str) -> Path:
        p = (self.output_dir / urllib.parse.unquote(rel)).resolve()
        root = self.output_dir.resolve()
        if root not in p.parents or not p.is_file() or ".parts" in p.parts:
            raise ApiError(404, "Datei nicht gefunden")
        return p

    def recordings_delete(self, q, body, rel):
        p = self.safe_path(rel)
        c = self.conn()
        active = c.execute("SELECT 1 FROM timers WHERE status='recording' AND output=?", (str(p),)).fetchone()
        if active:
            raise ApiError(409, "Aufnahme läuft noch")
        p.unlink()
        return {"ok": True}

    ROUTES = [
        ("GET", r"/api/status", "status"),
        ("GET", r"/api/channels", "channels_"),
        ("DELETE", r"/api/channels/([a-z0-9-]+)", "channels_delete"),
        ("GET", r"/api/directory", "directory_list"),
        ("POST", r"/api/directory/add", "directory_add"),
        ("GET", r"/api/epg", "epg_"),
        ("GET", r"/api/search", "search"),
        ("POST", r"/api/epg/update", "epg_update"),
        ("GET", r"/api/timers", "timers_list"),
        ("POST", r"/api/timers", "timers_add"),
        ("DELETE", r"/api/timers/(\d+)", "timers_delete"),
        ("GET", r"/api/series", "series_list"),
        ("POST", r"/api/series", "series_add"),
        ("DELETE", r"/api/series/(\d+)", "series_delete"),
        ("GET", r"/api/recordings", "recordings"),
        ("DELETE", r"/api/recordings/(.+)", "recordings_delete"),
    ]


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"tv-recorder/{__version__}"

        def log_message(self, fmt, *args):
            log.debug("%s %s", self.address_string(), fmt % args)

        # -- Hilfen ----------------------------------------------------
        def _send(self, status: int, data: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def _authorized(self) -> bool:
            if not app.password:
                return True
            h = self.headers.get("Authorization", "")
            if h.startswith("Basic "):
                try:
                    _, _, pw = base64.b64decode(h[6:]).decode().partition(":")
                    if hmac.compare_digest(pw, app.password):
                        return True
                except Exception:
                    pass
            self._send(401, b"Anmeldung erforderlich", "text/plain; charset=utf-8",
                       {"WWW-Authenticate": 'Basic realm="tv-recorder", charset="UTF-8"'})
            return False

        def _dispatch(self) -> None:
            if not self._authorized():
                return
            url = urllib.parse.urlsplit(self.path)
            path = url.path
            if self.command in ("GET", "HEAD") and path in ("/", "/index.html"):
                return self._send(200, app.index_html, "text/html; charset=utf-8")
            if self.command in ("GET", "HEAD") and path.startswith("/recordings/"):
                return self._file(path[len("/recordings/"):])
            q = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
            body = {}
            if self.command in ("POST", "PUT"):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    try:
                        body = json.loads(self.rfile.read(n))
                    except ValueError:
                        return self._json(400, {"error": "Ungültiges JSON"})
            # Schutz vor Cross-Site-Requests fremder Webseiten
            if self.command in ("POST", "DELETE") and self.headers.get("X-Requested-With") != "tv-recorder":
                return self._json(403, {"error": "Header X-Requested-With: tv-recorder fehlt"})
            for method, pattern, name in App.ROUTES:
                m = re.fullmatch(pattern, path)
                if m and method == ("GET" if self.command == "HEAD" else self.command):
                    try:
                        return self._json(200, getattr(app, name)(q, body, *m.groups()))
                    except ApiError as e:
                        return self._json(e.status, {"error": str(e)})
                    except Exception as e:
                        log.exception("API-Fehler")
                        return self._json(500, {"error": str(e)})
            self._json(404, {"error": "Nicht gefunden"})

        def _file(self, rel: str) -> None:
            try:
                p = app.safe_path(rel)
            except ApiError as e:
                return self._json(e.status, {"error": str(e)})
            size = p.stat().st_size
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            if p.suffix == ".ts":
                ctype = "video/mp2t"
            start, end, status = 0, size - 1, 200
            rng = self.headers.get("Range")
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng or "")
            if m and (m[1] or m[2]):
                if m[1]:
                    start = int(m[1])
                    end = min(int(m[2]), size - 1) if m[2] else size - 1
                else:
                    start = max(0, size - int(m[2]))
                if start > end or start >= size:
                    return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
                status = 206
            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if "download" in self.path:
                self.send_header("Content-Disposition",
                                 f"attachment; filename*=UTF-8''{urllib.parse.quote(p.name)}")
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                with p.open("rb") as f:
                    f.seek(start)
                    left = length
                    while left > 0:
                        chunk = f.read(min(1 << 20, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

        do_GET = do_HEAD = do_POST = do_DELETE = _dispatch

    return Handler


def serve(app: App, host: str = "0.0.0.0", port: int = 8080) -> ThreadingHTTPServer:
    """Startet den Webserver in einem Hintergrund-Thread."""
    server = ThreadingHTTPServer((host, port), make_handler(app))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="web", daemon=True).start()
    log.info("Weboberfläche auf http://%s:%d/", host if host != "0.0.0.0" else "<rechner>", port)
    return server


def from_env(db_path: Path) -> App:
    return App(db_path, Path(os.environ.get("TVREC_OUTPUT", "recordings")),
               password=os.environ.get("TVREC_WEB_PASSWORD") or None)
