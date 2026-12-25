"""Senderverzeichnis: Sender aus der offenen iptv-org-Liste übernehmen.

Nachgebaut nach dem Senderverzeichnis von MacTV
(https://github.com/noestreich/mactv, MIT): Das Verzeichnis wird nur auf
ausdrückliche Anforderung geladen, nicht beim Start. Man durchsucht es und
übernimmt einzelne Sender in die eigene Senderliste.

Die Einträge sind ungeprüfte Fremddaten. Das Verzeichnis wird von
Freiwilligen gepflegt, nicht von den Sendern und nicht von tv-recorder;
Verfügbarkeit und Rechtelage der Streams können sich jederzeit ändern. Im
Repository stehen deshalb keine Adressen daraus.

Einstellungen:
    TVREC_DIRECTORY_URL  Adresse der Liste (Standard: iptv-org, Deutschland);
                         ``off`` schaltet das Verzeichnis ab.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from urllib.parse import urlparse

from .channels import (Channel, builtin_channels, channel_keys, match_key, parse_m3u, read_source,
                       slugify, tvg_key)

DEFAULT_URL = "https://iptv-org.github.io/iptv/countries/de.m3u"
SOURCE_NAME = "iptv-org"
NOTICE = ("Quelle: iptv-org, ein offenes Verzeichnis, das nicht von tv-recorder gepflegt oder geprüft "
          "wird. Verfügbarkeit und Rechtelage der Streams können sich jederzeit ändern.")
CACHE_SECONDS = 3600

# Sammel-Umleiter für FAST-Kanäle (Pluto TV, Rakuten & Co.), keine Fernsehsender
AGGREGATOR_HOSTS = {"jmp2.uk"}


def directory_url() -> str | None:
    url = os.environ.get("TVREC_DIRECTORY_URL", DEFAULT_URL).strip()
    return None if url.lower() in ("", "off", "0", "aus", "false") else url


@dataclass
class DirectoryChannel:
    """Ein Eintrag des Verzeichnisses, bewusst getrennt von ``Channel``."""
    nr: int
    name: str
    url: str
    group: str = ""
    flags: list[str] = field(default_factory=list)
    tvg_id: str = ""

    @property
    def geo_blocked(self) -> bool:
        return any("geo" in f.lower() for f in self.flags)

    @property
    def country(self) -> str:
        base = self.tvg_id.split("@", 1)[0]
        return base.rsplit(".", 1)[-1].lower() if "." in base else ""

    @property
    def host(self) -> str:
        return (urlparse(self.url).hostname or "").lower()

    @property
    def aggregator(self) -> bool:
        return self.host in AGGREGATOR_HOSTS

    @property
    def categories(self) -> list[str]:
        return [c.strip() for c in self.group.split(";") if c.strip()]

    def as_dict(self) -> dict:
        d = asdict(self)
        d.update(geo_blocked=self.geo_blocked, country=self.country, host=self.host,
                 aggregator=self.aggregator, categories=self.categories)
        return d


def parse(text: str) -> list[DirectoryChannel]:
    """Nur http(s)-Adressen; doppelte Name+URL entfernt, nach Namen sortiert."""
    seen: set[str] = set()
    items = []
    for e in parse_m3u(text):
        if not e.url.lower().startswith(("http://", "https://")):
            continue
        if f"{e.name}|{e.url}" in seen:
            continue
        seen.add(f"{e.name}|{e.url}")
        items.append(e)
    items.sort(key=lambda e: (e.name.casefold(), e.url))
    return [DirectoryChannel(i + 1, e.name, e.url, e.group, list(e.flags), e.tvg_id)
            for i, e in enumerate(items)]


_cache: tuple[float, str, list[DirectoryChannel]] | None = None
_lock = threading.Lock()


def load(refresh: bool = False, timeout: float = 20) -> list[DirectoryChannel]:
    """Lädt das Verzeichnis (eine Stunde zwischengespeichert)."""
    global _cache
    url = directory_url()
    if not url:
        raise RuntimeError("Das Senderverzeichnis ist abgeschaltet (TVREC_DIRECTORY_URL=off).")
    with _lock:
        if not refresh and _cache and _cache[1] == url and time.monotonic() - _cache[0] < CACHE_SECONDS:
            return _cache[2]
    entries = parse(read_source(url, timeout))
    if not entries:
        raise RuntimeError("Das Verzeichnis enthielt keine Sender.")
    with _lock:
        _cache = (time.monotonic(), url, entries)
    return entries


def filter_entries(entries: list[DirectoryChannel], query: str = "", german_only: bool = True,
                   category: str = "") -> list[DirectoryChannel]:
    q = query.casefold().strip()
    out = []
    for e in entries:
        if german_only and (e.aggregator or e.country not in ("de", "")):
            continue
        if category and category not in e.categories:
            continue
        if q and q not in e.name.casefold():
            continue
        out.append(e)
    return out


def categories(entries: list[DirectoryChannel]) -> list[str]:
    return sorted({c for e in entries for c in e.categories}, key=str.casefold)


def _keys(entry: DirectoryChannel) -> set[str]:
    keys = {match_key(entry.name)[0]}
    k = tvg_key(entry.tvg_id) if entry.tvg_id else None
    if k:
        keys.add(k)
    return keys


def known_channel(entry: DirectoryChannel, channels: list[Channel] | None = None) -> Channel | None:
    """Passender Standardsender (z. B. „RTL Zwei (576p)“ → RTLZWEI), sonst None."""
    keys = _keys(entry)
    for ch in channels if channels is not None else builtin_channels():
        if keys & channel_keys(ch):
            return ch
    return None


def guess_epg_id(entry: DirectoryChannel, epg_ids: list[str]) -> str | None:
    """Kanal-ID der EPG-Quelle mit gleichem Schlüssel („Sport1.de@SD“ ↔ „SPORT1.de“)."""
    keys = _keys(entry)
    for cid in epg_ids:
        if tvg_key(cid) in keys or match_key(cid)[0] in keys:
            return cid
    return None


def to_user_entry(entry: DirectoryChannel, epg_ids: list[str] | None = None) -> dict:
    """Eintrag für die eigene Senderliste; bekannte Sender behalten Namen und Programmdaten."""
    known = known_channel(entry)
    name = known.name if known else re.sub(r"\s*\(\d{3,4}[pi]\)", "", entry.name).strip()
    item = {"name": name, "url": entry.url,
            "origin": SOURCE_NAME, "tvg_id": entry.tvg_id, "added": int(time.time())}
    if not known:
        epg_id = guess_epg_id(entry, epg_ids or [])
        if epg_id:
            item["epg_id"] = epg_id
    if entry.flags:
        item["flags"] = entry.flags
    return item


def epg_ids_from_meta(value: str | None) -> list[str]:
    try:
        return [str(x) for x in json.loads(value)] if value else []
    except ValueError:
        return []


def entry_id(entry: DirectoryChannel) -> str:
    return slugify(entry.name)
