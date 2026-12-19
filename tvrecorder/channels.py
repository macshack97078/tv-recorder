"""Senderliste und Auflösung der Stream-URLs.

Die Standardliste stammt aus MacTV (https://github.com/noestreich/mactv, MIT).
Eigene Sender lassen sich über eine JSON-Datei ergänzen oder überschreiben
(siehe ``load_channels``).
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Channel:
    name: str
    url: str
    resolver: str | None = None  # z. B. "zdf": URL wird zur Laufzeit ermittelt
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
]


def load_channels(path: str | os.PathLike | None = None) -> list[Channel]:
    """Standardsender plus optionale Einträge aus einer JSON-Datei.

    Format: ``[{"name": "...", "url": "...", "resolver": null, "epg_id": "..."}]``. Ein Eintrag
    mit gleichem Namen ersetzt den Standardsender.
    """
    channels = {c.id: c for c in DEFAULT_CHANNELS}
    path = path or os.environ.get("TVREC_CHANNELS")
    if path and Path(path).is_file():
        for entry in json.loads(Path(path).read_text(encoding="utf-8")):
            ch = Channel(
                name=entry["name"],
                url=entry["url"],
                resolver=entry.get("resolver"),
                aliases=tuple(entry.get("aliases", ())),
                epg_id=entry.get("epg_id"),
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


RESOLVERS = {"zdf": resolve_zdf}


def stream_url(channel: Channel) -> str:
    """Liefert die aktuelle Stream-URL; fällt bei Fehlern auf die feste URL zurück."""
    resolver = RESOLVERS.get(channel.resolver or "")
    if resolver:
        try:
            url = resolver()
            if url:
                return url
        except Exception:  # Netzwerk/API-Fehler: feste URL ist der Fallback
            pass
    return channel.url
