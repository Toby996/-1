from __future__ import annotations

from dataclasses import dataclass
from urllib.request import Request, urlopen
from urllib.parse import urljoin


@dataclass
class M3U8KeyInfo:
    method: str
    uri: str
    iv_hex: str = ""


@dataclass
class M3U8MediaInfo:
    playlist_url: str
    segment_urls: list[str]
    key_info: M3U8KeyInfo | None
    duration: float
    media_sequence: int


@dataclass
class M3U8VariantInfo:
    quality_label: str
    playlist_url: str


def fetch_text(url: str, headers: dict[str, str] | None = None) -> str:
    req = Request(url, headers=headers or {})
    with urlopen(req, timeout=30) as response:
        return response.read().decode("utf-8", errors="ignore")


def parse_master_playlist(master_url: str, content: str) -> list[M3U8VariantInfo]:
    lines = [x.strip() for x in content.splitlines()]
    output: list[M3U8VariantInfo] = []
    for i, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF:"):
            continue
        detail = line.split(":", 1)[1]
        quality = "Auto"
        for part in detail.split(","):
            part = part.strip()
            if part.startswith("RESOLUTION="):
                value = part.split("=", 1)[1]
                quality = f"{value.split('x')[-1]}p"
        if i + 1 < len(lines):
            child = lines[i + 1]
            if child and not child.startswith("#"):
                output.append(M3U8VariantInfo(quality, urljoin(master_url, child)))
    return output


def parse_media_playlist(media_url: str, content: str) -> M3U8MediaInfo:
    lines = [x.strip() for x in content.splitlines() if x.strip()]
    segment_urls: list[str] = []
    duration = 0.0
    key_info: M3U8KeyInfo | None = None
    media_sequence = 0
    for line in lines:
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            media_sequence = int(line.split(":", 1)[1] or 0)
            continue
        if line.startswith("#EXTINF:"):
            value = line.split(":", 1)[1].split(",", 1)[0].strip()
            try:
                duration += float(value)
            except ValueError:
                pass
            continue
        if line.startswith("#EXT-X-KEY:"):
            attrs = _parse_attrs(line.split(":", 1)[1])
            method = attrs.get("METHOD", "")
            uri = attrs.get("URI", "").strip('"')
            if method and uri:
                key_info = M3U8KeyInfo(method=method, uri=urljoin(media_url, uri), iv_hex=attrs.get("IV", ""))
            continue
        if not line.startswith("#"):
            segment_urls.append(urljoin(media_url, line))

    return M3U8MediaInfo(
        playlist_url=media_url,
        segment_urls=segment_urls,
        key_info=key_info,
        duration=duration,
        media_sequence=media_sequence,
    )


def _parse_attrs(text: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    items: list[str] = []
    buf: list[str] = []
    in_quotes = False
    for ch in text:
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch == "," and not in_quotes:
            items.append("".join(buf).strip())
            buf.clear()
            continue
        buf.append(ch)
    if buf:
        items.append("".join(buf).strip())

    for item in items:
        if "=" not in item:
            continue
        key, value = item.split("=", 1)
        attrs[key.strip()] = value.strip()
    return attrs
