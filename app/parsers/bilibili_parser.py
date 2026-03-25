from __future__ import annotations

from app.parsers.ytdlp_parser import YtDlpParser


class BilibiliParser(YtDlpParser):
    name = "bilibili"
    domain_keywords = ("bilibili.com/video/", "b23.tv/")