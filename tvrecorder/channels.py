"""Senderliste und Auflösung der Stream-URLs.

Die öffentlich-rechtlichen Sender und ihre Stream-Adressen stammen aus MacTV
(https://github.com/noestreich/mactv, MIT).

Private Sender (RTL, ProSieben, Sat.1 …) haben keinen frei nutzbaren
Internet-Stream. In SD-Qualität sind sie aber unverschlüsselt über Satellit
(Astra 19,2° Ost) und in vielen Kabelnetzen zu empfangen. Die Stream-Adresse
kommt deshalb von einem Empfänger im Heimnetz, der eine M3U-Senderliste
anbietet (FRITZ!Box Cable, SAT>IP-Server, TVHeadend, HDHomeRun, Enigma2 …),
siehe ``TVREC_TUNER_M3U`` und ``resolve_tuner``.

Eigene Sender lassen sich über eine JSON-Datei ergänzen oder überschreiben
(siehe ``load_channels``).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Channel:
    name: str
    url: str
    resolver: str | None = None  # "zdf" oder "tuner": URL wird zur Laufzeit ermittelt
    aliases: tuple[str, ...] = field(default=())
    epg_id: str | None = None    # Kanal-ID in der XMLTV-Quelle

    @property
    def id(self) -> str:
        return slugify(self.name)


def slugify(text: str) -> str:
    text = text.lower().strip()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


DEFAULT_CHANNELS: list[Channel] = [
    Channel("Das Erste", "https://daserste-live.ard-mcdn.de/daserste/live/hls/de/master.m3u8", aliases=("ard",), epg_id="Das.Erste.de"),
    Channel("ZDF", "https://zdf-hls-18.akamaized.net/hls/live/2016501/de/high/master.m3u8", resolver="zdf", epg_id="ZDF.de"),
    Channel("RBB Berlin", "https://rbb-hls-berlin.akamaized.net/hls/live/2017824/rbb_berlin/master.m3u8", epg_id="RBB.de"),
    Channel("Arte", "https://artesimulcast.akamaized.net/hls/live/2030993/artelive_de/index.m3u8", epg_id="ARTE.de"),
    Channel("One", "https://mcdn-one.ard.de/ardone/hls/master.m3u8", epg_id="ONE.de"),
    Channel("Welt", "https://w-live2weltcms.akamaized.net/hls/live/2041019/Welt-LivePGM/index.m3u8", epg_id="WELT.de"),
    Channel("ZDFneo", "https://zdf-hls-16.akamaized.net/hls/live/2016499/de/veryhigh/master.m3u8", epg_id="ZDFneo.de"),
    Channel("ZDFinfo", "https://zdf-hls-17.akamaized.net/hls/live/2016500/de/veryhigh/master.m3u8", epg_id="ZDFinfo.de"),
    Channel("WDR", "https://wdrfs247.akamaized.net/hls/live/681509/wdr_msl4_fs247/index.m3u8", epg_id="WDR.de"),
    Channel("Phoenix", "https://zdf-hls-19.akamaized.net/hls/live/2016502/de/veryhigh/master.m3u8", epg_id="PHOENIX.de"),
    Channel("3sat", "https://zdf-hls-18.akamaized.net/hls/live/2016501/dach/veryhigh/master.m3u8", epg_id="3sat.de"),
    Channel("ARD Alpha", "https://mcdn.br.de/br/fs/ard_alpha/hls/de/master.m3u8", epg_id="ARD.alpha.de"),
    Channel("KiKA", "https://kikageohls.akamaized.net/hls/live/2022693/livetvkika_de/master.m3u8", epg_id="KIKA.de"),
    Channel("Tagesschau24", "https://tagesschau.akamaized.net/hls/live/2020115/tagesschau/tagesschau_1/master.m3u8", epg_id="tagesschau24.de"),
    Channel("BR Fernsehen", "https://mcdn.br.de/br/fs/bfs_sued/hls/de/master.m3u8", epg_id="BR.de"),
    Channel("HR Fernsehen", "https://hrhls.akamaized.net/hls/live/2024525/hrhls/master.m3u8", epg_id="HR.de"),
    Channel("MDR Sachsen", "https://mdrtvsnhls.akamaized.net/hls/live/2016928/mdrtvsn/master.m3u8", epg_id="MDR.de"),
    Channel("NDR NDS", "https://mcdn.ndr.de/ndr/hls/ndr_fs/ndr_nds/master.m3u8", epg_id="NDR.de"),
    Channel("Radio Bremen TV", "https://rbhlslive.akamaized.net/hls/live/2020435/rbfs/master.m3u8"),
    Channel("SR Fernsehen", "https://srfs.akamaized.net/hls/live/689649/srfsgeo/index.m3u8", epg_id="SWR/SR.de"),
    Channel("SWR BW", "https://swrbwd-hls.akamaized.net/hls/live/2018672/swrbwd/master.m3u8", epg_id="SWR/SR.de"),
    Channel("NDR International", "https://ndrint.akamaized.net/hls/live/2020766/ndr_int/index.m3u8"),
    Channel("Deluxe Music", "https://sdn-global-live-streaming-packager-cache.3qsdn.com/13456/13456_264_live.m3u8", epg_id="DELUXE.MUSIC.de"),
    Channel("Deluxe Dance", "https://sdn-global-live-streaming-packager-cache.3qsdn.com/64733/64733_264_live.m3u8"),
    Channel("Deluxe Rap", "https://sdn-global-live-streaming-packager-cache.3qsdn.com/65183/65183_264_live.m3u8"),
    # Privatsender mit eigenem, frei zugänglichem Stream
    Channel("Bibel TV", "https://bibint01.iptv-playoutcenter.de/bibint01/bibint01.stream_all/playlist.m3u8", epg_id="Bibel.TV.de"),
]


def _tuner(name: str, epg_id: str, *aliases: str) -> Channel:
    """Privatsender: die Stream-Adresse liefert der eigene Empfänger (siehe ``resolve_tuner``)."""
    return Channel(name, "", resolver="tuner", aliases=aliases, epg_id=epg_id)


# Frei empfangbare Privatsender in SD (Astra 19,2° Ost, viele Kabelnetze).
# Die Aliase sind die Namen, unter denen Empfänger die Sender üblicherweise führen.
PRIVATE_CHANNELS: list[Channel] = [
    _tuner("RTL", "RTL.de", "RTL Television"),
    _tuner("Sat.1", "SAT.1.de", "Sat1"),
    _tuner("ProSieben", "ProSieben.de", "Pro7", "Pro 7"),
    _tuner("VOX", "VOX.de"),
    _tuner("Kabel Eins", "kabel.eins.de", "kabel1", "Kabel 1"),
    _tuner("RTLZWEI", "RTLZWEI.de", "RTL2", "RTL II", "RTL Zwei"),
    _tuner("Super RTL", "SUPER.RTL.de"),
    _tuner("n-tv", "ntv.de"),
    _tuner("Nitro", "NITRO.de", "RTL Nitro"),
    _tuner("RTLup", "RTLup.de", "RTLplus"),
    _tuner("VOXup", "VOXup.de"),
    _tuner("Sixx", "sixx.de"),
    _tuner("Sat.1 Gold", "SAT.1.Gold.de", "Sat1 Gold"),
    _tuner("ProSieben Maxx", "ProSieben.MAXX.de", "Pro7 Maxx"),
    _tuner("Kabel Eins Doku", "kabel.eins.Doku.de", "kabel1 Doku"),
    _tuner("Tele 5", "Tele.5.de", "Tele5"),
    _tuner("DMAX", "DMAX.de"),
    _tuner("TLC", "TLC.de"),
    _tuner("Sport1", "SPORT1.de", "Sport 1"),
    _tuner("Eurosport 1", "Eurosport.1.de", "Eurosport", "Eurosport 1 Deutschland"),
    _tuner("Comedy Central", "Comedy.Central.de"),
    _tuner("Disney Channel", "Disney.Channel.de"),
    _tuner("Toggo plus", "TOGGO.plus.de"),
    _tuner("Welt Doku", "N24.DOKU.de", "N24 Doku"),
]


def load_channels(path: str | os.PathLike | None = None) -> list[Channel]:
    """Standardsender plus optionale Einträge aus einer JSON-Datei.

    Format: ``[{"name": "...", "url": "...", "resolver": null, "epg_id": "..."}]``. Ein Eintrag
    mit gleichem Namen ersetzt den Standardsender. Für einen Privatsender reicht
    ``{"name": "RTL", "url": "..."}``: die EPG-Kennung wird übernommen.
    """
    channels = {c.id: c for c in DEFAULT_CHANNELS + PRIVATE_CHANNELS}
    path = path or os.environ.get("TVREC_CHANNELS")
    if path and Path(path).is_file():
        for entry in json.loads(Path(path).read_text(encoding="utf-8")):
            known = channels.get(slugify(entry["name"]))
            ch = Channel(
                name=entry["name"],
                url=entry["url"],
                resolver=entry.get("resolver"),
                aliases=tuple(entry.get("aliases", known.aliases if known else ())),
                epg_id=entry.get("epg_id", known.epg_id if known else None),
            )
            channels[ch.id] = ch
    return list(channels.values())


def find_channel(query: str, channels: list[Channel] | None = None) -> Channel:
    channels = channels if channels is not None else load_channels()
    key = slugify(query)
    for ch in channels:
        if key == ch.id or key in (slugify(a) for a in ch.aliases):
            return ch
    names = ", ".join(c.name for c in channels)
    raise KeyError(f"Unbekannter Sender '{query}'. Verfügbar: {names}")


# --- ZDF ------------------------------------------------------------------
# Die ZDF-Livestream-URL wechselt; sie wird wie in MacTV über die öffentliche
# API der ZDF-Website ermittelt. Das Token ist das Web-Token von zdf.de und
# lässt sich per Umgebungsvariable überschreiben, falls das ZDF es ändert.
ZDF_TOKEN = os.environ.get("TVREC_ZDF_TOKEN", "ahBaeMeekaiy5ohsai4bee4ki6Oopoi5quailieb")
ZDF_PLAYER_ID = "ngplayer_2_4"
ZDF_CANONICAL = "zdf-live-beitrag-100"


def _http_json(req: urllib.request.Request, timeout: float = 15) -> dict:
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def resolve_zdf(timeout: float = 15) -> str | None:
    body = json.dumps({
        "operationName": "VideoByCanonical",
        "query": "query VideoByCanonical($canonical:String!){videoByCanonical(canonical:$canonical)"
                 "{currentMedia{nodes{ptmdTemplate id}}}}",
        "variables": {"canonical": ZDF_CANONICAL},
    }).encode()
    gql = urllib.request.Request(
        "https://api.zdf.de/graphql", data=body, method="POST",
        headers={"api-auth": f"Bearer {ZDF_TOKEN}", "content-type": "application/json",
                 "referer": "https://www.zdf.de/"},
    )
    root = _http_json(gql, timeout)
    nodes = (((root.get("data") or {}).get("videoByCanonical") or {}).get("currentMedia") or {}).get("nodes") or []
    if not nodes or not nodes[0].get("ptmdTemplate"):
        return None
    path = nodes[0]["ptmdTemplate"].replace("{playerId}", ZDF_PLAYER_ID).strip()
    meta = urllib.request.Request(
        "https://api.zdf.de" + path,
        headers={"Api-Auth": f"Bearer {ZDF_TOKEN}",
                 "Accept": "application/vnd.de.zdf.v1.0+json;charset=UTF-8",
                 "Referer": "https://www.zdf.de/"},
    )
    data = _http_json(meta, timeout)
    for prio in data.get("priorityList", []):
        for form in prio.get("formitaeten", []):
            if form.get("type") != "h264_aac_ts_http_m3u8_http":
                continue
            for qual in form.get("qualities", []):
                if qual.get("quality") != "auto":
                    continue
                tracks = (qual.get("audio") or {}).get("tracks") or []
                if tracks and tracks[0].get("uri"):
                    return tracks[0]["uri"]
    return None


# --- Eigener Empfänger (Privatsender) ----------------------------------------
# TVREC_TUNER_M3U nennt eine oder mehrere M3U-Senderlisten (URL oder Datei,
# getrennt durch Leerzeichen oder Komma), zum Beispiel
#   FRITZ!Box Cable:  http://fritz.box/dvb/m3u/tvsd.m3u
#   TVHeadend:        http://tvheadend:9981/playlist/channels
#   HDHomeRun:        http://hdhomerun.local/lineup.m3u
# Der Sender wird über seinen Namen (oder einen Alias) gefunden. SD-Einträge
# haben Vorrang, weil die HD-Fassungen der Privatsender verschlüsselt sind.
TUNER_CACHE_SECONDS = 600
_tuner_cache: dict[str, tuple[float, list[tuple[str, str]]]] = {}
_tuner_lock = threading.Lock()


class NoSourceError(LookupError):
    """Für den Sender ist keine Stream-Adresse bekannt."""


def tuner_sources() -> list[str]:
    return [s for s in re.split(r"[\s,]+", os.environ.get("TVREC_TUNER_M3U", "")) if s]


def parse_m3u(text: str) -> list[tuple[str, str]]:
    """Liefert (Sendername, URL) aus einer M3U-Liste."""
    entries: list[tuple[str, str]] = []
    name = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            name = line.rsplit(",", 1)[-1].strip() if "," in line else None
            if not name:
                m = re.search(r'tvg-name="([^"]+)"', line)
                name = m.group(1) if m else None
        elif line and not line.startswith("#"):
            if name:
                entries.append((name, line))
            name = None
    return entries


def _read_source(src: str, timeout: float) -> str:
    if re.match(r"^[a-z]+://", src, re.I):
        req = urllib.request.Request(src, headers={"User-Agent": "tv-recorder"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")
    return Path(src).read_text(encoding="utf-8", errors="replace")


def tuner_playlist(timeout: float = 15) -> list[tuple[str, str]]:
    """Alle Einträge der konfigurierten Empfänger-Listen (10 Minuten zwischengespeichert)."""
    entries: list[tuple[str, str]] = []
    for src in tuner_sources():
        with _tuner_lock:
            cached = _tuner_cache.get(src)
            if cached and time.monotonic() - cached[0] < TUNER_CACHE_SECONDS:
                entries += cached[1]
                continue
        items = parse_m3u(_read_source(src, timeout))
        with _tuner_lock:
            _tuner_cache[src] = (time.monotonic(), items)
        entries += items
    return entries


def _match_key(name: str) -> tuple[str, bool]:
    """Vergleichsschlüssel ohne Satzzeichen; zweiter Wert: HD-Fassung."""
    key = re.sub(r"[^a-z0-9]+", "", slugify(name))
    if key.endswith("hd"):
        return key[:-2], True
    if key.endswith("sd"):
        return key[:-2], False
    return key, False


def match_tuner(channel: Channel, entries: list[tuple[str, str]]) -> str | None:
    wanted = {_match_key(n)[0] for n in (channel.name, *channel.aliases)}
    hd_url = None
    for name, url in entries:
        key, hd = _match_key(name)
        if key in wanted:
            if not hd:
                return url
            hd_url = hd_url or url
    return hd_url


def resolve_tuner(channel: Channel, timeout: float = 15) -> str | None:
    return match_tuner(channel, tuner_playlist(timeout))


RESOLVERS = {"zdf": lambda channel: resolve_zdf(), "tuner": resolve_tuner}


def stream_url(channel: Channel) -> str:
    """Liefert die aktuelle Stream-URL; fällt bei Fehlern auf die feste URL zurück.

    Ist gar keine Adresse bekannt (Privatsender ohne Empfänger), gibt es
    ``NoSourceError``.
    """
    resolver = RESOLVERS.get(channel.resolver or "")
    if resolver:
        try:
            url = resolver(channel)
            if url:
                return url
        except Exception:  # Netzwerk/API-Fehler: feste URL ist der Fallback
            if not channel.url:
                raise
    if not channel.url:
        if channel.resolver == "tuner" and not tuner_sources():
            raise NoSourceError(
                f"Für {channel.name} ist kein Empfänger eingerichtet: TVREC_TUNER_M3U setzen "
                "oder den Sender mit URL in der Senderdatei (TVREC_CHANNELS) eintragen.")
        raise NoSourceError(f"{channel.name} steht in keiner Senderliste des Empfängers.")
    return channel.url
