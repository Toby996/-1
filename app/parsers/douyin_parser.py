from __future__ import annotations

from app.parsers.ytdlp_parser import YtDlpParser


class DouyinParser(YtDlpParser):
    name = "douyin"
    domain_keywords = ("douyin.com/", "iesdouyin.com/")