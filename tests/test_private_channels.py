"""Privatsender über die M3U-Senderliste eines Empfängers im Heimnetz."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tvrecorder import channels as chmod
from tvrecorder.channels import (NoSourceError, PRIVATE_CHANNELS, find_channel, load_channels,
                                 match_tuner, parse_m3u, stream_url)
from tvrecorder.channels import Channel
from tvrecorder.recorder import Recording

TZ = ZoneInfo("Europe/Berlin")

# Aufbau wie die Liste einer FRITZ!Box Cable (gekürzt, Adressen erfunden)
FRITZ_M3U = """#EXTM3U
#EXTINF:0,RTL Television
#EXTVLCOPT:network-caching=1000
rtsp://192.168.178.1:554/?freq=330&bw=8&msys=dvbc&mtype=256qam&sr=6900&specinv=0&pids=0,16,17,18,20,44,201,202,203,204,205
#EXTINF:0,RTL HD
#EXTVLCOPT:network-caching=1000
rtsp://192.168.178.1:554/?freq=450&pids=0,1
#EXTINF:0,ProSieben HD
rtsp://192.168.178.1:554/?freq=466&pids=0,2
#EXTINF:0,ProSieben Austria
rtsp://192.168.178.1:554/?freq=474&pids=0,3
#EXTINF:0,SAT.1
rtsp://192.168.178.1:554/?freq=474&pids=0,4
#EXTINF:0,SAT.1 Gold
rtsp://192.168.178.1:554/?freq=474&pids=0,5
#EXTINF:-1 tvg-id="x" tvg-name="kabel eins",
http://tvheadend:9981/stream/channelid/123
"""


@pytest.fixture
def no_tuner(monkeypatch):
    monkeypatch.delenv("TVREC_TUNER_M3U", raising=False)
    chmod._tuner_cache.clear()


@pytest.fixture
def fritz_tuner(tmp_path, monkeypatch):
    m3u = tmp_path / "tvsd.m3u"
    m3u.write_text(FRITZ_M3U, encoding="utf-8")
    monkeypatch.setenv("TVREC_TUNER_M3U", str(m3u))
    chmod._tuner_cache.clear()
    yield m3u
    chmod._tuner_cache.clear()


def test_private_channels_listed_with_epg():
    ids = {c.id for c in load_channels()}
    for name in ("rtl", "sat-1", "prosieben", "vox", "kabel-eins", "rtlzwei", "super-rtl", "n-tv"):
        assert name in ids
    assert find_channel("pro7").name == "ProSieben"
    assert find_channel("RTL2").name == "RTLZWEI"
    assert all(c.epg_id and c.resolver == "tuner" for c in PRIVATE_CHANNELS)
    assert len(ids) == len(load_channels())  # keine doppelten Kennungen


def test_parse_m3u():
    entries = parse_m3u(FRITZ_M3U)
    assert entries[0].name == "RTL Television"
    assert entries[0].url.startswith("rtsp://") and "network-caching" not in entries[0].url
    assert ("kabel eins", "http://tvheadend:9981/stream/channelid/123") in [(e.name, e.url) for e in entries]


def test_match_prefers_sd_and_exact_names():
    entries = parse_m3u(FRITZ_M3U)
    assert "freq=330" in match_tuner(find_channel("rtl"), entries)        # SD vor HD
    assert "pids=0,2" in match_tuner(find_channel("prosieben"), entries)  # nur HD vorhanden
    assert "pids=0,4" in match_tuner(find_channel("sat-1"), entries)      # nicht Sat.1 Gold
    assert "pids=0,5" in match_tuner(find_channel("sat-1-gold"), entries)
    assert "channelid/123" in match_tuner(find_channel("kabel-eins"), entries)
    assert match_tuner(find_channel("vox"), entries) is None


def test_stream_url_from_tuner(fritz_tuner):
    assert "freq=330" in stream_url(find_channel("rtl"))
    with pytest.raises(NoSourceError, match="keiner Senderliste"):
        stream_url(find_channel("vox"))


def test_without_tuner_clear_error(no_tuner, tmp_path):
    with pytest.raises(NoSourceError, match="Senderverzeichnis"):
        stream_url(find_channel("rtl"))
    now = datetime.now(TZ)
    rec = Recording(channel=find_channel("rtl"), start=now, end=now + timedelta(minutes=5),
                    pre_padding=timedelta(0), post_padding=timedelta(0), output_dir=tmp_path)
    result = rec.run()  # bricht sofort ab statt bis zum Ende zu warten
    assert not result.ok and "TVREC_TUNER_M3U" in result.message and result.seconds == 0


def test_own_url_keeps_epg(tmp_path, no_tuner):
    f = tmp_path / "sender.json"
    f.write_text(json.dumps([{"name": "VOX", "url": "http://receiver/vox.ts"}]), encoding="utf-8")
    vox = find_channel("vox", load_channels(f))
    assert vox.epg_id == "VOX.de" and stream_url(vox) == "http://receiver/vox.ts"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg fehlt")
def test_records_private_channel_via_tuner(live_hls, tmp_path, monkeypatch):
    url, _ = live_hls
    m3u = tmp_path / "tuner.m3u"
    m3u.write_text(f"#EXTM3U\n#EXTINF:0,RTL Television\n{url}\n", encoding="utf-8")
    monkeypatch.setenv("TVREC_TUNER_M3U", str(m3u))
    chmod._tuner_cache.clear()
    now = datetime.now(TZ)
    rec = Recording(channel=find_channel("rtl"), title="Test", start=now,
                    end=now + timedelta(seconds=4), pre_padding=timedelta(0),
                    post_padding=timedelta(0), output_dir=tmp_path / "out")
    result = rec.run()
    assert result.ok, result.message
    assert result.output.name.endswith("RTL - Test.mp4")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg fehlt")
def test_switches_to_next_address_when_first_is_dead(live_hls, tmp_path, monkeypatch):
    url, _ = live_hls
    dead = url.replace("live.m3u8", "gibtsnicht.m3u8")
    ch = Channel("Zwei Adressen", dead)
    from tvrecorder import recorder as recmod
    monkeypatch.setattr(recmod, "stream_sources", lambda c: [dead, url])
    now = datetime.now(TZ)
    rec = Recording(channel=ch, start=now, end=now + timedelta(seconds=8), pre_padding=timedelta(0),
                    post_padding=timedelta(0), output_dir=tmp_path / "out", retry_delay=0.5)
    result = rec.run()
    assert result.ok, result.message
