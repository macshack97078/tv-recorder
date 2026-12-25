"""Senderverzeichnis (iptv-org) wie in MacTV: laden auf Anforderung, Sender übernehmen."""

from __future__ import annotations

import json

import pytest

from tvrecorder import channels as chmod
from tvrecorder import directory
from tvrecorder.channels import find_channel, load_channels, stream_sources, user_channels_path

# Aufbau wie die iptv-org-Länderliste (CRLF, Adressen erfunden)
SAMPLE = "\r\n".join([
    "#EXTM3U",
    '#EXTINF:-1 tvg-id="RTL.de@SD" group-title="General",RTL',
    "https://example.invalid/rtl/playlist.m3u8",
    '#EXTINF:-1 tvg-id="RTLZwei.de@Schweiz" group-title="General",RTL Zwei Schweiz (540p)',
    "https://example.invalid/rtl2ch.m3u8",
    '#EXTINF:-1 tvg-id="DMAX.de@SD" group-title="Documentary",DMAX (576p) [Geo-blocked]',
    "http://example.invalid/dmax/index.m3u8",
    '#EXTINF:-1 tvg-id="Kanal.de@SD" group-title="News;General",Neuer Kanal (720p) [Not 24/7]',
    "https://example.invalid/neu.m3u8",
    '#EXTINF:-1 tvg-id="Foo.us@SD" group-title="Movies",Foo Movies',
    "https://jmp2.uk/foo",
    '#EXTINF:-1 tvg-id="RTL.de@SD" group-title="General",RTL',
    "https://example.invalid/rtl/playlist.m3u8",
    "#EXTINF:-1,Nur RTSP",
    "rtsp://example.invalid/x",
    "",
])


@pytest.fixture
def sample_dir(tmp_path, monkeypatch):
    f = tmp_path / "de.m3u"
    f.write_text(SAMPLE, encoding="utf-8", newline="")
    monkeypatch.setenv("TVREC_DIRECTORY_URL", str(f))
    monkeypatch.delenv("TVREC_TUNER_M3U", raising=False)
    directory._cache = None
    chmod._tuner_cache.clear()
    yield f
    directory._cache = None


def test_parse_like_mactv(sample_dir):
    entries = directory.load()
    names = [e.name for e in entries]
    assert names == sorted(names, key=str.casefold)
    assert names.count("RTL") == 1                       # doppelt entfernt
    assert "Nur RTSP" not in names                       # nur http(s)
    dmax = next(e for e in entries if e.name.startswith("DMAX"))
    assert dmax.name == "DMAX (576p)" and dmax.flags == ["Geo-blocked"] and dmax.geo_blocked
    neu = next(e for e in entries if e.name.startswith("Neuer"))
    assert neu.categories == ["News", "General"] and neu.country == "de"


def test_filter(sample_dir):
    entries = directory.load()
    german = directory.filter_entries(entries)
    assert "Foo Movies" not in [e.name for e in german]  # Ausland und FAST-Umleiter
    assert "Foo Movies" in [e.name for e in directory.filter_entries(entries, german_only=False)]
    assert [e.name for e in directory.filter_entries(entries, "dmax")] == ["DMAX (576p)"]
    assert [e.name for e in directory.filter_entries(entries, category="News")] == ["Neuer Kanal (720p)"]


def test_known_channels(sample_dir):
    by_name = {e.name: e for e in directory.load()}
    assert directory.known_channel(by_name["RTL"]).name == "RTL"
    assert directory.known_channel(by_name["DMAX (576p)"]).name == "DMAX"
    assert directory.known_channel(by_name["RTL Zwei Schweiz (540p)"]) is None


def test_add_known_private_channel_keeps_epg(sample_dir):
    rtl = next(e for e in directory.load() if e.name == "RTL")
    chmod.save_user_channel(directory.to_user_entry(rtl))
    ch = find_channel("rtl")
    assert ch.origin == "iptv-org" and ch.epg_id == "RTL.de" and ch.resolver == "tuner"
    assert stream_sources(ch) == ["https://example.invalid/rtl/playlist.m3u8"]
    assert len(load_channels()) == len({c.id for c in load_channels()})
    assert chmod.remove_user_channel("rtl")
    assert find_channel("rtl").url == ""


def test_add_new_channel_guesses_epg(sample_dir):
    neu = next(e for e in directory.load() if e.name.startswith("Neuer"))
    item = directory.to_user_entry(neu, ["Kanal.de", "RTL.de"])
    assert item["name"] == "Neuer Kanal" and item["epg_id"] == "Kanal.de"
    chmod.save_user_channel(item)
    saved = json.loads(user_channels_path().read_text(encoding="utf-8"))
    assert saved[0]["origin"] == "iptv-org"
    assert find_channel("neuer-kanal").epg_id == "Kanal.de"


def test_directory_off(monkeypatch):
    monkeypatch.setenv("TVREC_DIRECTORY_URL", "off")
    directory._cache = None
    with pytest.raises(RuntimeError, match="abgeschaltet"):
        directory.load()


def test_tuner_before_directory_url(sample_dir, tmp_path, monkeypatch):
    rtl = next(e for e in directory.load() if e.name == "RTL")
    chmod.save_user_channel(directory.to_user_entry(rtl))
    m3u = tmp_path / "tuner.m3u"
    m3u.write_text("#EXTM3U\n#EXTINF:0,RTL Television\nrtsp://receiver/rtl\n", encoding="utf-8")
    monkeypatch.setenv("TVREC_TUNER_M3U", str(m3u))
    assert stream_sources(find_channel("rtl")) == ["rtsp://receiver/rtl", "https://example.invalid/rtl/playlist.m3u8"]
