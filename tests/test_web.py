"""JSON-API und Dateiauslieferung der Weboberfläche."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from tvrecorder import db, epg, web
from tvrecorder.channels import Channel

CHANNELS = [Channel("Das Erste", "http://invalid/ard.m3u8", epg_id="Das.Erste.de"),
            Channel("Ohne EPG", "http://invalid/x.m3u8")]


@pytest.fixture
def server(tmp_path):
    db_path = tmp_path / "t.db"
    conn = db.connect(db_path)
    base = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    ts = int(base.timestamp())
    epg.store(conn, [epg.Programme("das-erste", ts, ts + 5400, "Tatort: Test", None, "Beschreibung"),
                     epg.Programme("das-erste", ts + 5400, ts + 6000, "Tagesthemen")])
    out = tmp_path / "rec"
    out.mkdir()
    (out / "film.mp4").write_bytes(bytes(range(256)) * 4)
    (out / ".parts").mkdir()
    (out / ".parts" / "x.part01.ts").write_bytes(b"x")
    (tmp_path / "geheim.mp4").write_bytes(b"geheim")

    def start(password=None):
        app = web.App(db_path, out, channels=CHANNELS, password=password)
        srv = web.serve(app, "127.0.0.1", 0)
        return srv, f"http://127.0.0.1:{srv.server_address[1]}"

    servers = []

    def factory(password=None):
        srv, url = start(password)
        servers.append(srv)
        return url, ts

    yield factory
    for s in servers:
        s.shutdown()


def call(url, method="GET", body=None, headers=None, raw=False):
    h = {"X-Requested-With": "tv-recorder", **(headers or {})}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            payload = r.read()
            return r.status, (payload if raw else json.loads(payload)), dict(r.headers)
    except urllib.error.HTTPError as e:
        payload = e.read()
        try:
            payload = json.loads(payload)
        except ValueError:
            pass
        return e.code, payload, dict(e.headers)


def test_index_and_status(server):
    url, _ = server()
    code, html, _ = call(url + "/", raw=True)
    assert code == 200 and b"TV-Recorder" in html
    code, st, _ = call(url + "/api/status")
    assert st["programmes"] == 2 and st["recording"] == 0


def test_epg_search_timer_flow(server):
    url, ts = server()
    _, rows, _ = call(f"{url}/api/epg?start={ts - 60}&end={ts + 7200}")
    assert [r["title"] for r in rows] == ["Tatort: Test", "Tagesthemen"]
    assert rows[0]["timer"] is None
    code, t, _ = call(url + "/api/timers", "POST", {"programme_id": rows[0]["id"]})
    assert code == 200 and t["status"] == "scheduled"
    assert call(url + "/api/timers", "POST", {"programme_id": rows[0]["id"]})[0] == 409
    _, found, _ = call(url + "/api/search?q=tatort")
    assert found[0]["timer"]["status"] == "scheduled"
    assert call(f"{url}/api/timers/{t['id']}", "DELETE")[0] == 200
    assert call(url + "/api/timers")[1] == []


def test_manual_timer_validation(server):
    url, ts = server()
    assert call(url + "/api/timers", "POST", {"channel": "gibts-nicht", "start": ts, "stop": ts + 60})[0] == 400
    assert call(url + "/api/timers", "POST", {"channel": "das-erste", "start": ts, "stop": ts - 60})[0] == 400
    code, t, _ = call(url + "/api/timers", "POST", {"channel": "das-erste", "start": ts, "stop": ts + 60, "title": "X"})
    assert code == 200 and t["title"] == "X"


def test_series(server):
    url, _ = server()
    code, r, _ = call(url + "/api/series", "POST", {"title": "Tatort", "channel": "das-erste", "skip_repeats": True})
    assert code == 200 and r["timers"] == 1
    _, rows, _ = call(url + "/api/series")
    assert rows[0]["upcoming"] == 1
    assert call(f"{url}/api/series/{r['id']}", "DELETE")[0] == 200
    assert call(url + "/api/timers")[1] == []


def test_post_requires_header(server):
    url, _ = server()
    req = urllib.request.Request(url + "/api/series", data=b'{"title":"x"}', method="POST")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 403


def test_recordings_range_and_traversal(server):
    url, _ = server()
    _, rows, _ = call(url + "/api/recordings")
    assert [r["path"] for r in rows] == ["film.mp4"]
    code, data, h = call(url + "/recordings/film.mp4", headers={"Range": "bytes=10-19"}, raw=True)
    assert code == 206 and data == bytes(range(10, 20)) and h["Content-Range"] == "bytes 10-19/1024"
    assert call(url + "/recordings/..%2Fgeheim.mp4", raw=True)[0] == 404
    assert call(url + "/recordings/.parts/x.part01.ts", raw=True)[0] == 404
    assert call(url + "/api/recordings/film.mp4", "DELETE")[0] == 200
    assert call(url + "/api/recordings")[1] == []


def test_password(server):
    url, _ = server(password="geheim")
    assert call(url + "/api/status")[0] == 401
    auth = {"Authorization": "Basic " + base64.b64encode(b"egal:geheim").decode()}
    assert call(url + "/api/status", headers=auth)[0] == 200
    wrong = {"Authorization": "Basic " + base64.b64encode(b"egal:falsch").decode()}
    assert call(url + "/api/status", headers=wrong)[0] == 401


def test_directory_api(tmp_path, monkeypatch):
    from tvrecorder import directory
    m3u = tmp_path / "de.m3u"
    m3u.write_text('#EXTM3U\n#EXTINF:-1 tvg-id="VOX.de@SD" group-title="General",VOX\n'
                   'https://example.invalid/vox.m3u8\n', encoding="utf-8")
    monkeypatch.setenv("TVREC_DIRECTORY_URL", str(m3u))
    directory._cache = None
    app = web.App(tmp_path / "t.db", tmp_path / "rec")  # Senderliste wird jedes Mal neu gelesen
    srv = web.serve(app, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        st, data, _ = call(url + "/api/directory")
        assert st == 200 and "nicht von tv-recorder gepflegt oder geprüft" in data["notice"]
        vox = data["channels"][0]
        assert vox["known"] == "VOX" and not vox["added"]
        st, _, _ = call(url + "/api/directory/add", "POST", {"nrs": [vox["nr"]]})
        assert st == 200
        chans = {c["id"]: c for c in call(url + "/api/channels")[1]}
        assert chans["vox"]["origin"] == "iptv-org" and chans["vox"]["ready"] and chans["vox"]["has_epg"]
        assert call(url + "/api/directory")[1]["channels"][0]["added"]
        assert call(url + "/api/channels/vox", "DELETE")[0] == 200
        assert call(url + "/api/channels/vox", "DELETE")[0] == 404
        assert not {c["id"]: c for c in call(url + "/api/channels")[1]}["vox"]["ready"]
    finally:
        srv.shutdown()
        directory._cache = None
