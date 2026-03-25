from __future__ import annotations

import html
import json
import re
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import requests
from yt_dlp import YoutubeDL
from yt_dlp.networking import Request

try:
    import websocket
except ImportError:  # pragma: no cover - handled by runtime fallback message
    websocket = None

from app.core.models import AppSettings, VideoFormat, VideoInfo
from app.executors.m3u8_utils import fetch_text, parse_master_playlist
from app.parsers.base_parser import BaseParser


class _SilentYdlLogger:
    def debug(self, _message: str) -> None:
        return

    def info(self, _message: str) -> None:
        return

    def warning(self, _message: str) -> None:
        return

    def error(self, _message: str) -> None:
        return


class MissAVParser(BaseParser):
    name = "missav"
    _url_re = re.compile(r"https?://(?:www\.)?missav\.(?:ws|com|ai|xxx|live)/[^\s?#]+", re.IGNORECASE)
    _m3u8_re = re.compile(r"https?://[^\"'\\\s<>]+?\.m3u8(?:\?[^\"'\\\s<>]*)?", re.IGNORECASE)
    _label_near_url_re = re.compile(
        r"(?P<label>\d{3,4}p)[^\"'\n\r]{0,160}?(?P<url>https?://[^\"'\\\s<>]+?\.m3u8(?:\?[^\"'\\\s<>]*)?)"
        r"|(?P<url2>https?://[^\"'\\\s<>]+?\.m3u8(?:\?[^\"'\\\s<>]*)?)[^\"'\n\r]{0,160}?(?P<label2>\d{3,4}p)",
        re.IGNORECASE,
    )
    _direct_re = re.compile(r"https?://[^\"'\\\s<>]+?\.(?:mp4|mpd)(?:\?[^\"'\\\s<>]*)?", re.IGNORECASE)
    _blocked_markers = (
        "Just a moment",
        "Enable JavaScript and cookies to continue",
        "Checking if the site connection is secure",
        "Please turn JavaScript on and reload the page",
    )
    _ignored_media_hosts = (
        "media-hls.saawsedge.com",
        "edge-hls.saawsedge.com",
        "ads.",
        "doubleclick.net",
        "googlesyndication.com",
    )
    _preferred_qualities = ("2160p", "1440p", "1080p", "720p", "540p", "480p", "360p", "240p")

    def can_handle(self, url: str) -> bool:
        return bool(self._url_re.search(url.strip()))

    def parse(self, url: str, settings: AppSettings) -> VideoInfo:
        html_text = ""
        fetch_error = ""
        try:
            html_text = self._fetch_page(url, settings)
        except RuntimeError as exc:
            fetch_error = str(exc)

        title = self._extract_title(html_text, url)
        thumbnail = self._extract_thumbnail(html_text)
        duration = self._extract_duration(html_text)
        formats = self._extract_formats(html_text, url)

        browser_error = ""
        if self._needs_browser_fallback(html_text, title, thumbnail, formats):
            try:
                browser_html = self._fetch_page_with_browser(url, settings)
            except RuntimeError as exc:
                browser_error = str(exc)
            else:
                merged_html = self._merge_html(browser_html, html_text)
                browser_title = self._extract_title(merged_html, url)
                browser_thumbnail = self._extract_thumbnail(merged_html)
                browser_duration = self._extract_duration(merged_html)
                browser_formats = self._extract_formats(merged_html, url)
                if browser_title and (not title or title == self._video_slug(url) or self._looks_blocked_text(title)):
                    title = browser_title
                if browser_thumbnail:
                    thumbnail = browser_thumbnail
                if browser_duration:
                    duration = browser_duration
                if browser_formats:
                    formats = browser_formats
                html_text = merged_html

        if not formats:
            if fetch_error and browser_error:
                raise RuntimeError(f"{fetch_error} 浏览器回退也失败: {browser_error}")
            if browser_error:
                raise RuntimeError(browser_error)
            if fetch_error:
                raise RuntimeError(fetch_error)
            raise RuntimeError("MissAV 页面未识别到可下载视频源。")

        slug = self._video_slug(url)
        return VideoInfo(
            platform=self.name,
            source_url=url,
            video_id=slug,
            title=title,
            uploader="MissAV",
            duration=duration,
            thumbnail=thumbnail,
            formats=formats,
            extra={"source": "missav"},
        )

    def _fetch_page(self, url: str, settings: AppSettings) -> str:
        headers = self._page_headers(url)
        errors: list[str] = []
        for params in self._ydl_request_candidates(settings):
            try:
                with YoutubeDL(params) as ydl:
                    response = ydl.urlopen(Request(url, headers=headers))
                    text = response.read().decode("utf-8", errors="ignore")
                if text and not self._looks_blocked_text(text):
                    return text
            except Exception as exc:
                errors.append(str(exc))

        try:
            response = requests.get(url, headers=headers, timeout=20)
            response.raise_for_status()
            if response.text and not self._looks_blocked_text(response.text):
                return response.text
        except Exception as exc:
            errors.append(str(exc))

        raise RuntimeError(self._map_fetch_errors(errors))

    def _ydl_request_candidates(self, settings: AppSettings) -> list[dict]:
        base = {"quiet": True, "no_warnings": True, "logger": _SilentYdlLogger(), "impersonate": "chrome-124"}
        candidates: list[dict] = []
        browser_order: list[str | None] = []
        preferred = str(settings.cookies_browser or "").strip()
        if preferred:
            browser_order.append(preferred)
        else:
            browser_order.extend(["edge", "chrome", "firefox"])
        browser_order.append(None)

        seen: set[str] = set()
        for browser in browser_order:
            key = browser or "__none__"
            if key in seen:
                continue
            seen.add(key)
            params = dict(base)
            if browser:
                params["cookiesfrombrowser"] = (browser,)
            candidates.append(params)

            fallback = {"quiet": True, "no_warnings": True, "logger": _SilentYdlLogger()}
            if browser:
                fallback["cookiesfrombrowser"] = (browser,)
            candidates.append(fallback)
        return candidates

    def _fetch_page_with_browser(self, url: str, settings: AppSettings) -> str:
        if websocket is None:
            raise RuntimeError("MissAV 浏览器回退不可用，缺少 websocket-client 依赖。")

        errors: list[str] = []
        for browser_path in self._browser_paths(settings):
            try:
                payload = self._capture_browser_payload(browser_path, url)
            except Exception as exc:
                errors.append(f"{Path(browser_path).name}: {exc}")
                continue

            html_text = str(payload.get("html") or "")
            sources = payload.get("sources") or []
            if not html_text and not sources:
                continue

            injected = self._inject_browser_sources(html_text, sources)
            if injected and (sources or not self._looks_blocked_text(injected)):
                return injected

        message = "MissAV 浏览器回退失败。"
        if errors:
            message = f"{message} {' | '.join(errors)}"
        raise RuntimeError(message)

    def _capture_browser_payload(self, browser_path: str, url: str) -> dict[str, object]:
        port = self._free_tcp_port()
        with tempfile.TemporaryDirectory(prefix="missav-cdp-") as profile_dir:
            process = subprocess.Popen(
                [
                    browser_path,
                    f"--remote-debugging-port={port}",
                    "--remote-allow-origins=*",
                    f"--user-data-dir={profile_dir}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-blink-features=AutomationControlled",
                    "--autoplay-policy=no-user-gesture-required",
                    "--window-size=1280,920",
                    "--window-position=-32000,-32000",
                    "--start-minimized",
                    url,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                target = self._wait_browser_target(port)
                ws = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=10)
                try:
                    ws.settimeout(0.3)
                    self._ws_call(ws, "Page.enable", msg_id=1)
                    self._ws_call(ws, "Runtime.enable", msg_id=2)
                    self._ws_call(ws, "Network.enable", msg_id=3)

                    html_text = ""
                    seen_requests: set[str] = set()
                    for tick in range(24):
                        time.sleep(1)
                        if tick in (2, 4, 6):
                            self._trigger_video_play(ws)
                        seen_requests.update(self._collect_network_requests(ws))
                        html_text = self._eval_text(ws, "document.documentElement.outerHTML", 1000 + tick)
                        if self._looks_blocked_text(html_text):
                            continue
                        if any(self._is_candidate_media_url(item) for item in seen_requests):
                            break

                    media_sources = self._probe_browser_sources(seen_requests, url)
                    if not media_sources:
                        inline_sources = self._extract_source_candidates(html_text)
                        media_sources = self._dedupe_candidate_items(inline_sources, strict=True)
                    return {"html": html_text, "sources": media_sources}
                finally:
                    ws.close()
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except Exception:
                    process.kill()

    def _browser_paths(self, settings: AppSettings) -> list[str]:
        preferred = str(settings.cookies_browser or "").strip().lower()
        browsers = []
        if preferred == "edge":
            browsers.extend(
                [
                    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                ]
            )
        if preferred == "chrome":
            browsers.extend(
                [
                    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                ]
            )
        browsers.extend(
            [
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            ]
        )

        resolved: list[str] = []
        seen: set[str] = set()
        for item in browsers:
            if not item or item in seen or not Path(item).exists():
                continue
            seen.add(item)
            resolved.append(item)
        return resolved

    def _wait_browser_target(self, port: int) -> dict[str, object]:
        last_error = ""
        endpoint = f"http://127.0.0.1:{port}/json"
        for _ in range(30):
            try:
                with urllib.request.urlopen(endpoint, timeout=5) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                pages = [item for item in payload if item.get("type") == "page"]
                if pages:
                    return pages[0]
            except Exception as exc:
                last_error = str(exc)
            time.sleep(1)
        raise RuntimeError(f"浏览器调试端口未就绪: {last_error or endpoint}")

    def _ws_call(self, ws, method: str, params: dict | None = None, msg_id: int = 1) -> dict:
        ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        while True:
            raw = ws.recv()
            data = json.loads(raw)
            if data.get("id") == msg_id:
                return data

    def _eval_text(self, ws, expression: str, msg_id: int) -> str:
        response = self._ws_call(ws, "Runtime.evaluate", {"expression": expression, "returnByValue": True}, msg_id=msg_id)
        result = response.get("result", {}).get("result", {})
        value = result.get("value")
        return value if isinstance(value, str) else ""

    def _trigger_video_play(self, ws) -> None:
        expression = """
        (() => {
            const selectors = [
                'button[data-plyr="play"]',
                '.plyr__control',
                '.vjs-big-play-button',
                'video'
            ];
            for (const selector of selectors) {
                const node = document.querySelector(selector);
                if (!node) {
                    continue;
                }
                if (typeof node.click === 'function') {
                    node.click();
                }
                if (typeof node.play === 'function') {
                    node.play().catch(() => {});
                }
            }
            return true;
        })()
        """
        try:
            self._ws_call(ws, "Runtime.evaluate", {"expression": expression, "returnByValue": True}, msg_id=int(time.time() * 1000) % 100000)
        except Exception:
            return

    def _collect_network_requests(self, ws) -> set[str]:
        items: set[str] = set()
        while True:
            try:
                raw = ws.recv()
            except Exception:
                break
            data = json.loads(raw)
            if data.get("method") != "Network.requestWillBeSent":
                continue
            url = str(data.get("params", {}).get("request", {}).get("url") or "").strip()
            if url:
                items.add(url)
        return items

    def _probe_browser_sources(self, requests_seen: set[str], page_url: str) -> list[dict[str, str]]:
        candidates = [{"url": item, "label": self._quality_from_url(item)} for item in requests_seen if self._is_candidate_media_url(item)]
        if not candidates:
            return []

        headers = self._media_headers(page_url)
        surrit_urls = [item["url"] for item in candidates if "surrit.com" in urlparse(item["url"]).netloc.lower()]
        if surrit_urls:
            expanded = self._expand_surrit_quality_urls(surrit_urls[0], headers)
            if expanded:
                return expanded
        return self._dedupe_candidate_items(candidates, strict=True)

    def _expand_surrit_quality_urls(self, playlist_url: str, headers: dict[str, str]) -> list[dict[str, str]]:
        matched = re.search(r"^(https://surrit\.com/[^/]+/)(\d{3,4}p)(/video\.m3u8(?:\?.*)?)$", playlist_url, re.IGNORECASE)
        if not matched:
            return [{"url": playlist_url, "label": self._quality_from_url(playlist_url)}]

        prefix = matched.group(1)
        suffix = matched.group(3)
        output: list[dict[str, str]] = []
        for quality in self._preferred_qualities:
            candidate = f"{prefix}{quality}{suffix}"
            try:
                text = self._fetch_playlist_text(candidate, headers)
            except Exception:
                continue
            if "#EXTM3U" not in text:
                continue
            output.append({"url": candidate, "label": quality})
        return output

    def _dedupe_candidate_items(self, items: list[dict[str, str]], strict: bool) -> list[dict[str, str]]:
        output: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in items:
            cleaned = self._normalize_media_url(item.get("url") or "")
            if not cleaned or cleaned in seen:
                continue
            if strict and not self._is_candidate_media_url(cleaned):
                continue
            seen.add(cleaned)
            output.append({"url": cleaned, "label": item.get("label") or self._quality_from_url(cleaned)})
        output.sort(key=lambda x: self._height_from_quality(x.get("label") or ""), reverse=True)
        return output

    def _inject_browser_sources(self, html_text: str, sources: list[dict[str, str]]) -> str:
        if not sources:
            return html_text
        payload = json.dumps(sources, ensure_ascii=False)
        block = f'\n<script id="__missav_browser_sources__" type="application/json">{payload}</script>\n'
        if "</body>" in html_text:
            return html_text.replace("</body>", f"{block}</body>", 1)
        return f"{html_text}{block}"

    def _merge_html(self, primary: str, secondary: str) -> str:
        if primary and secondary:
            return f"{primary}\n{secondary}"
        return primary or secondary

    def _needs_browser_fallback(self, html_text: str, title: str, thumbnail: str, formats: list[VideoFormat]) -> bool:
        return not html_text or self._looks_blocked_text(html_text) or not thumbnail or not formats or self._looks_blocked_text(title)

    def _map_fetch_errors(self, errors: list[str]) -> str:
        lower_errors = " | ".join(errors).lower()
        if "could not copy chrome cookie database" in lower_errors:
            return "MissAV 被站点验证拦截，且当前无法读取浏览器 Cookie。请先关闭 Edge/Chrome 后重试，或在设置中指定浏览器 Cookie。"
        if "admin" in lower_errors and "cookie" in lower_errors:
            return "MissAV 需要浏览器 Cookie，但当前读取权限不足。请以管理员身份运行，或先关闭浏览器后重试。"
        return "MissAV 页面访问失败。请先在浏览器打开该链接完成验证，再重试；如果仍失败，程序会自动尝试浏览器回退抓取播放流。"

    def _page_headers(self, url: str) -> dict[str, str]:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        return {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": origin + "/",
            "Origin": origin,
        }

    def _extract_title(self, html_text: str, url: str) -> str:
        for pattern in (
            r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+name=["\']twitter:title["\'][^>]+content=["\']([^"\']+)["\']',
            r"<title>([^<]+)</title>",
        ):
            value = self._find_first(pattern, html_text)
            if value:
                return self._clean_title(value)

        payload = self._extract_json_ld(html_text)
        for key in ("name", "headline"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return self._clean_title(value)
        return self._video_slug(url)

    def _extract_thumbnail(self, html_text: str) -> str:
        for pattern in (
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'poster=["\']([^"\']+)["\']',
        ):
            value = self._find_first(pattern, html_text)
            if value:
                return html.unescape(value)

        payload = self._extract_json_ld(html_text)
        thumb = payload.get("thumbnailUrl")
        if isinstance(thumb, str):
            return thumb.strip()
        if isinstance(thumb, list):
            for item in thumb:
                if isinstance(item, str) and item.strip():
                    return item.strip()
        return ""

    def _extract_duration(self, html_text: str) -> float:
        payload = self._extract_json_ld(html_text)
        duration = str(payload.get("duration") or "").strip()
        if duration:
            return self._parse_iso_duration(duration)
        return 0.0

    def _extract_formats(self, html_text: str, page_url: str) -> list[VideoFormat]:
        headers = self._media_headers(page_url)
        candidates = self._extract_source_candidates(html_text)
        if not candidates:
            return []
        primary_candidates = [item for item in candidates if self._is_primary_video_source(item["url"])]
        if primary_candidates:
            candidates = primary_candidates

        output: list[VideoFormat] = []
        seen_urls: set[str] = set()
        for index, item in enumerate(candidates, start=1):
            src = item["url"]
            if src in seen_urls:
                continue
            seen_urls.add(src)
            label = item["label"]
            if src.lower().endswith(".m3u8") or ".m3u8?" in src.lower():
                expanded = self._expand_m3u8_formats(src, headers)
                if expanded:
                    for fmt in expanded:
                        fmt.raw.setdefault("headers", headers)
                        output.append(fmt)
                    continue
                output.append(
                    VideoFormat(
                        format_id=f"missav-m3u8-{index}",
                        quality_label=label or "原始",
                        ext="mp4",
                        has_audio=True,
                        height=self._height_from_quality(label or ""),
                        protocol="m3u8",
                        url=src,
                        note="missav",
                        raw={"headers": headers, "source": "missav"},
                    )
                )
                continue

            output.append(
                VideoFormat(
                    format_id=f"missav-direct-{index}",
                    quality_label=label or self._quality_from_url(src) or "原始",
                    ext=self._guess_ext(src),
                    has_audio=True,
                    protocol="direct",
                    url=src,
                    note="missav",
                    raw={"download_url": src, "headers": headers, "source": "missav"},
                )
            )

        output.sort(key=lambda x: (x.height, x.width, x.quality_label), reverse=True)
        return output

    def _extract_source_candidates(self, html_text: str) -> list[dict[str, str]]:
        normalized_html = html_text.replace("\\/", "/")
        items: list[dict[str, str]] = []
        seen: set[str] = set()

        block_match = re.search(
            r'<script[^>]+id=["\']__missav_browser_sources__["\'][^>]*>(.*?)</script>',
            normalized_html,
            re.IGNORECASE | re.DOTALL,
        )
        if block_match:
            try:
                payload = json.loads(block_match.group(1).strip())
            except Exception:
                payload = []
            if isinstance(payload, list):
                for item in payload:
                    if not isinstance(item, dict):
                        continue
                    cleaned = self._normalize_media_url(str(item.get("url") or ""))
                    if cleaned and cleaned not in seen:
                        seen.add(cleaned)
                        items.append({"url": cleaned, "label": str(item.get("label") or "")})

        for match in self._label_near_url_re.finditer(normalized_html):
            label = match.group("label") or match.group("label2") or ""
            url = match.group("url") or match.group("url2") or ""
            cleaned = self._normalize_media_url(url)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                items.append({"url": cleaned, "label": label})

        for raw in self._m3u8_re.findall(normalized_html):
            cleaned = self._normalize_media_url(raw)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                items.append({"url": cleaned, "label": self._quality_from_url(cleaned)})

        for raw in self._direct_re.findall(normalized_html):
            cleaned = self._normalize_media_url(raw)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                items.append({"url": cleaned, "label": self._quality_from_url(cleaned)})

        return self._dedupe_candidate_items(items, strict=False)

    def _expand_m3u8_formats(self, playlist_url: str, headers: dict[str, str]) -> list[VideoFormat]:
        try:
            content = self._fetch_playlist_text(playlist_url, headers)
        except Exception:
            return []
        if "#EXT-X-STREAM-INF" not in content:
            return []
        variants = parse_master_playlist(playlist_url, content)
        output: list[VideoFormat] = []
        for index, variant in enumerate(variants, start=1):
            height = self._height_from_quality(variant.quality_label)
            output.append(
                VideoFormat(
                    format_id=f"missav-m3u8-{index}",
                    quality_label=variant.quality_label or "原始",
                    ext="mp4",
                    has_audio=True,
                    height=height,
                    protocol="m3u8",
                    url=variant.playlist_url,
                    note="missav",
                    raw={"headers": headers, "source": "missav"},
                )
            )
        return output

    def _fetch_playlist_text(self, playlist_url: str, headers: dict[str, str]) -> str:
        return fetch_text(playlist_url, headers=headers)

    def _extract_json_ld(self, html_text: str) -> dict:
        matched = re.search(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            html_text,
            re.IGNORECASE | re.DOTALL,
        )
        if not matched:
            return {}
        raw = matched.group(1).strip()
        try:
            payload = json.loads(raw)
        except Exception:
            return {}
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict):
                    return item
            return {}
        return payload if isinstance(payload, dict) else {}

    def _media_headers(self, page_url: str) -> dict[str, str]:
        parsed = urlparse(page_url)
        return {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Referer": page_url,
            "Origin": f"{parsed.scheme}://{parsed.netloc}",
        }

    def _is_candidate_media_url(self, url: str) -> bool:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if any(marker in host for marker in self._ignored_media_hosts):
            return False
        lowered = url.lower()
        if "surrit.com" in host and ".m3u8" in lowered:
            return True
        return host.endswith("missav.ws") and (".m3u8" in lowered or lowered.endswith(".mp4"))

    def _is_primary_video_source(self, url: str) -> bool:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        lowered = url.lower()
        return "surrit.com" in host and ".m3u8" in lowered

    def _looks_blocked_text(self, text: str) -> bool:
        if not text:
            return True
        lowered = text.lower()
        return any(marker.lower() in lowered for marker in self._blocked_markers)

    def _quality_from_url(self, url: str) -> str:
        matched = re.search(r"(\d{3,4})[xX](\d{3,4})", url)
        if matched:
            return f"{max(int(matched.group(1)), int(matched.group(2)))}p"
        matched = re.search(r"(\d{3,4}p)", url, re.IGNORECASE)
        if matched:
            return matched.group(1)
        return ""

    def _height_from_quality(self, quality: str) -> int:
        matched = re.search(r"(\d{3,4})p", quality, re.IGNORECASE)
        return int(matched.group(1)) if matched else 0

    def _guess_ext(self, url: str) -> str:
        leaf = Path(urlparse(url).path).name
        if "." in leaf:
            return leaf.rsplit(".", 1)[-1].lower()
        return "mp4"

    def _video_slug(self, url: str) -> str:
        path = urlparse(url).path.strip("/")
        if not path:
            return "missav"
        return path.rsplit("/", 1)[-1]

    def _normalize_media_url(self, url: str) -> str:
        return html.unescape(url).replace("\\/", "/").strip()

    def _parse_iso_duration(self, value: str) -> float:
        matched = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value.strip(), re.IGNORECASE)
        if not matched:
            return 0.0
        hours = int(matched.group(1) or 0)
        minutes = int(matched.group(2) or 0)
        seconds = int(matched.group(3) or 0)
        return float(hours * 3600 + minutes * 60 + seconds)

    def _clean_title(self, value: str) -> str:
        title = html.unescape(value).strip()
        title = re.sub(r"\s*[-|]\s*MISSAV.*$", "", title, flags=re.IGNORECASE)
        return title or "MissAV"

    def _find_first(self, pattern: str, text: str) -> str | None:
        matched = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        return matched.group(1).strip() if matched else None

    def _free_tcp_port(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])
