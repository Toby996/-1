from __future__ import annotations

import html
import json
import re
from urllib.parse import urlsplit, urlunsplit

import requests

from app.core.models import AppSettings, VideoFormat, VideoInfo
from app.parsers.ytdlp_parser import YtDlpParser


class TwitterParser(YtDlpParser):
    name = "twitter"
    domain_keywords = ("twitter.com/", "x.com/", "mobile.twitter.com/")
    _status_re = re.compile(
        r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(?:(?:i/web|i)/status|[^/\s]+/status)/\d+(?:\?[^\s]*)?",
        re.IGNORECASE,
    )
    _url_re = re.compile(r"https?://[^\s]+", re.IGNORECASE)
    _trim_chars = ".,;:!?)]}\"'，。；：！？）】》」』"

    def can_handle(self, url: str) -> bool:
        text = url.strip()
        return bool(self._status_re.search(text))

    def parse(self, url: str, settings: AppSettings) -> VideoInfo:
        items = self.parse_many(url, settings)
        if not items:
            raise RuntimeError("未识别到可下载视频。")
        return items[0]

    def parse_many(self, url: str, settings: AppSettings) -> list[VideoInfo]:
        normalized = self._normalize_url(url)
        try:
            return super().parse_many(normalized, settings)
        except Exception as exc:
            if self._should_try_fallback(str(exc)):
                fallback = self._parse_with_fallback(normalized)
                if fallback:
                    return fallback
            raise

    def _parse_with_fallback(self, url: str) -> list[VideoInfo] | None:
        info = self._parse_with_fxapi(url)
        if info:
            return info
        info = self._parse_with_vxapi(url)
        if info:
            return info
        return self._parse_with_savetwitter(url)

    def _parse_with_fxapi(self, url: str) -> list[VideoInfo] | None:
        status_id = self._find_status_id(url)
        if not status_id:
            return None
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json",
        }
        try:
            resp = requests.get(f"https://api.fxtwitter.com/status/{status_id}", headers=headers, timeout=20)
            resp.raise_for_status()
            payload = resp.json()
        except Exception:
            return None

        if not isinstance(payload, dict):
            return None
        tweet = payload.get("tweet")
        if not isinstance(tweet, dict):
            return None
        media = tweet.get("media")
        if not isinstance(media, dict):
            return None
        videos = media.get("videos")
        if not isinstance(videos, list) or not videos:
            return None

        raw_text = tweet.get("raw_text")
        if isinstance(raw_text, dict):
            raw_text = raw_text.get("text")

        author = tweet.get("author")
        uploader = "twitter"
        if isinstance(author, dict):
            uploader = str(author.get("screen_name") or author.get("name") or "twitter")

        title = str(tweet.get("text") or raw_text or "Twitter Video").strip() or "Twitter Video"
        output: list[VideoInfo] = []
        total = len(videos)
        for index, video in enumerate(videos, start=1):
            if not isinstance(video, dict):
                continue
            formats = self._build_fx_formats(video)
            if not formats:
                continue
            item_title = title if total == 1 else f"{title} ({index}/{total})"
            output.append(
                VideoInfo(
                    platform="twitter",
                    source_url=url,
                    video_id=f"{status_id}-{index}" if total > 1 else status_id,
                    title=item_title,
                    uploader=uploader,
                    duration=float(video.get("duration") or 0.0),
                    thumbnail=str(video.get("thumbnail_url") or ""),
                    formats=formats,
                    extra={"fallback": True, "source": "fxtwitter", "entry_index": index, "entry_count": total},
                )
            )
        return output or None

    def _build_fx_formats(self, video: dict) -> list[VideoFormat]:
        candidates = video.get("variants") or video.get("formats") or []
        if not isinstance(candidates, list):
            candidates = []
        if not candidates and video.get("url"):
            candidates = [{"url": video.get("url"), "container": "mp4"}]

        output: list[VideoFormat] = []
        seen_urls: set[str] = set()
        for idx, item in enumerate(candidates, start=1):
            if not isinstance(item, dict):
                continue
            href = str(item.get("url") or "").strip()
            if not href or href in seen_urls:
                continue
            seen_urls.add(href)
            content_type = str(item.get("content_type") or "").lower()
            container = str(item.get("container") or "").lower()
            if ".mp4" not in href.lower() and "video/mp4" not in content_type and container != "mp4":
                continue
            width, height = self._extract_size(href, video)
            quality = self._build_quality_label(width, height, int(item.get("bitrate") or 0), idx)
            output.append(
                VideoFormat(
                    format_id=f"tw-fx-{idx}",
                    quality_label=quality,
                    ext="mp4",
                    has_audio=True,
                    width=width,
                    height=height,
                    fps=0,
                    protocol="direct",
                    url=href,
                    note="fallback",
                    raw={"download_url": href, "source": "fxtwitter", "bitrate": int(item.get("bitrate") or 0)},
                )
            )
        output.sort(key=lambda x: (x.height, x.width), reverse=True)
        return output

    def _extract_size(self, url: str, video: dict) -> tuple[int, int]:
        m = re.search(r"/(\d+)x(\d+)/", url)
        if m:
            return int(m.group(1)), int(m.group(2))
        return int(video.get("width") or 0), int(video.get("height") or 0)

    def _build_quality_label(self, width: int, height: int, bitrate: int, index: int) -> str:
        if width and height:
            return f"{max(width, height)}p"
        if bitrate > 0:
            return f"{max(1, bitrate // 1000)}kbps"
        return f"mp4-{index}"

    def _parse_with_vxapi(self, url: str) -> list[VideoInfo] | None:
        status_id = self._find_status_id(url)
        if not status_id:
            return None
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json",
        }
        try:
            resp = requests.get(f"https://api.vxtwitter.com/Twitter/status/{status_id}", headers=headers, timeout=20)
            resp.raise_for_status()
            payload = resp.json()
        except Exception:
            return None

        if not isinstance(payload, dict):
            return None

        output: list[VideoInfo] = []

        media_items = payload.get("media_extended")
        if isinstance(media_items, list):
            total = len(media_items)
            for media_index, item in enumerate(media_items, start=1):
                if not isinstance(item, dict):
                    continue
                media_type = str(item.get("type") or "").lower()
                if media_type and media_type not in ("video", "animated_gif", "gif"):
                    continue
                href = str(item.get("url") or "").strip()
                if not href or ".mp4" not in href.lower():
                    continue

                size = item.get("size")
                width = int(size.get("width") or 0) if isinstance(size, dict) else 0
                height = int(size.get("height") or 0) if isinstance(size, dict) else 0
                if not width or not height:
                    width, height = self._extract_size(href, {})

                formats = [
                    VideoFormat(
                        format_id=f"tw-vx-{media_index}",
                        quality_label=self._build_quality_label(width, height, 0, media_index),
                        ext="mp4",
                        has_audio=True,
                        width=width,
                        height=height,
                        fps=0,
                        protocol="direct",
                        url=href,
                        note="fallback",
                        raw={"download_url": href, "source": "vxtwitter"},
                    )
                ]
                base_title = str(payload.get("text") or "Twitter Video").strip() or "Twitter Video"
                output.append(
                    VideoInfo(
                        platform="twitter",
                        source_url=url,
                        video_id=f"{payload.get('tweetID') or status_id}-{media_index}" if total > 1 else str(payload.get("tweetID") or status_id),
                        title=base_title if total == 1 else f"{base_title} ({media_index}/{total})",
                        uploader=str(payload.get("user_screen_name") or payload.get("user_name") or "twitter"),
                        duration=float(item.get("duration_millis") or 0) / 1000.0 if item.get("duration_millis") else 0.0,
                        thumbnail=str(item.get("thumbnail_url") or ""),
                        formats=formats,
                        extra={"fallback": True, "source": "vxtwitter", "entry_index": media_index, "entry_count": total},
                    )
                )

        if not output:
            return None
        return output

    def _parse_with_savetwitter(self, url: str) -> list[VideoInfo] | None:
        api = "https://savetwitter.net/api/ajaxSearch"
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Origin": "https://savetwitter.net",
            "Referer": "https://savetwitter.net/zh-cn3",
        }
        body = {"q": url, "lang": "en", "cftoken": ""}
        for _ in range(2):
            try:
                resp = requests.post(api, data=body, headers=headers, timeout=20)
                resp.raise_for_status()
                payload = json.loads(resp.text)
                html_data = payload.get("data") or ""
                if not html_data:
                    continue

                links = re.findall(
                    r'href="([^"]+)"[^>]*>.*?Download MP4\s*\(([^)]+)\)',
                    html_data,
                    re.IGNORECASE | re.DOTALL,
                )
                if not links:
                    continue
                thumb = self._find_first(r'<img src="([^"]+)"', html_data)
                title = html.unescape(self._find_first(r"<h3>(.*?)</h3>", html_data) or "Twitter Video")
                twid = self._find_first(r'id="TwitterId"\s+value="(\d+)"', html_data) or self._find_status_id(url) or "unknown"
                duration_text = self._find_first(r"<h3>.*?</h3>\s*<p>([^<]+)</p>", html_data)
                duration = self._parse_duration(duration_text or "")

                formats: list[VideoFormat] = []
                for idx, (href, quality) in enumerate(links, start=1):
                    formats.append(
                        VideoFormat(
                            format_id=f"tw-direct-{idx}",
                            quality_label=quality.strip(),
                            ext="mp4",
                            has_audio=True,
                            protocol="direct",
                            url=href,
                            note="fallback",
                            raw={"download_url": href, "source": "savetwitter"},
                        )
                    )
                return [
                    VideoInfo(
                        platform="twitter",
                        source_url=url,
                        video_id=twid,
                        title=title,
                        uploader="twitter",
                        duration=duration,
                        thumbnail=thumb or "",
                        formats=formats,
                        extra={"fallback": True, "source": "savetwitter"},
                    )
                ]
            except Exception:
                continue
        return None

    def _find_first(self, pattern: str, text: str) -> str | None:
        m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        return m.group(1).strip() if m else None

    def _find_status_id(self, url: str) -> str | None:
        m = re.search(r"/status/(\d+)", url)
        return m.group(1) if m else None

    def _parse_duration(self, value: str) -> float:
        parts = [p for p in value.strip().split(":") if p.isdigit()]
        if not parts:
            return 0.0
        sec = 0
        for p in parts:
            sec = sec * 60 + int(p)
        return float(sec)

    def _should_try_fallback(self, error_text: str) -> bool:
        lower = error_text.lower()
        blocked = ("private", "login required", "protected", "cookie")
        return not any(token in lower for token in blocked)

    def _normalize_url(self, raw: str) -> str:
        text = raw.strip()
        first_url = self._url_re.search(text)
        if first_url:
            text = first_url.group(0)
        text = text.strip(self._trim_chars)
        text = text.replace("mobile.twitter.com/", "twitter.com/")
        text = text.replace("www.x.com/", "x.com/")
        text = text.replace("www.twitter.com/", "twitter.com/")
        if "t.co/" in text.lower() and not self._status_re.search(text):
            resolved = self._resolve_short_url(text)
            if resolved:
                text = resolved
        status = self._extract_status_url(text)
        if status:
            text = status
        return text.replace("x.com/", "twitter.com/")

    def _resolve_short_url(self, url: str) -> str | None:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        }
        try:
            resp = requests.get(url, allow_redirects=True, timeout=15, headers=headers, stream=True)
            final_url = resp.url
            resp.close()
            return final_url or None
        except Exception:
            return None

    def _extract_status_url(self, text: str) -> str | None:
        m = self._status_re.search(text)
        if not m:
            return None
        candidate = m.group(0).strip(self._trim_chars)
        parts = urlsplit(candidate)
        safe_path = re.sub(r"/+$", "", parts.path)
        return urlunsplit((parts.scheme, parts.netloc, safe_path, parts.query, ""))
