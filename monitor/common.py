"""Source requests, time conversion and small HTML helpers."""
import html
import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

UTC = timezone.utc
ET = ZoneInfo("America/New_York")
MONTHS = dict(zip(
    "january february march april may june july august september october november december".split(),
    range(1, 13),
))
MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
TAG = re.compile(r"<[^>]+>")
ATTR = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


class SourceError(ValueError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class SameHostRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        before, after = urlsplit(req.full_url), urlsplit(newurl)
        if after.scheme != "https" or after.netloc != before.netloc:
            raise SourceError("源地址返回未经配置的重定向")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = build_opener(SameHostRedirect())


def request(url, headers=None, timeout=12, default_agent=False):
    if urlsplit(url).scheme != "https":
        raise SourceError("仅支持 HTTPS 数据源")
    request_headers = {} if default_agent else {
        "User-Agent": "PreciousMetalsUSMacroMonitor/1.0 (personal research dashboard)",
    }
    request_headers.update(headers or {})
    req = Request(url, headers=request_headers)
    try:
        with OPENER.open(req, timeout=timeout) as reply:
            data = reply.read(3_000_001)
            if len(data) > 3_000_000:
                raise SourceError("响应超出 3 MB")
            return data.decode(reply.headers.get_content_charset() or "utf-8-sig"), reply.headers
    except HTTPError as exc:
        retry = exc.headers.get("Retry-After", "")
        if retry and not retry.isdigit():
            try:
                retry = max(0, int((parsedate_to_datetime(retry) - datetime.now(UTC)).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                retry = 0
        if exc.code in (401, 403, 429):
            raise SourceError(f"HTTP {exc.code}，按源站限制退避", max(3600, int(retry or 0))) from None
        raise SourceError(f"HTTP {exc.code}", int(retry or 0)) from None


def get_json(url, headers=None):
    data, _ = request(url, headers)
    return json.loads(data)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def instant(value):
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise SourceError("数据源时间缺少时区")
    return parsed.astimezone(UTC)


def et_time(day, hour, minute):
    return iso(datetime.combine(day, datetime.min.time(), ET).replace(hour=hour, minute=minute))


def clean(markup):
    return " ".join(html.unescape(TAG.sub(" ", markup)).split())


def month_number(value):
    full = value.strip(".").lower()
    matches = [number for name, number in MONTHS.items() if name.startswith(full)]
    if len(matches) != 1:
        raise SourceError("不识别的月份")
    return matches[0]


def period_key(year, month):
    return f"{int(year):04d}-{month_number(month):02d}"


def previous_month(period):
    year, month = map(int, period.split("-"))
    return f"{year:04d}-{month-1:02d}" if month > 1 else f"{year-1:04d}-12"


def table_rows(markup, **wanted):
    for opening in re.finditer(r"<table\b([^>]*)>", markup, re.I):
        props = {k: a or b for k, a, b in ATTR.findall(opening[1])}
        if any(props.get(key) != value for key, value in wanted.items()):
            continue
        closing = re.search(r"</table\s*>", markup[opening.end():], re.I)
        if not closing:
            break
        table = markup[opening.end():opening.end() + closing.start()]
        return [
            [(dict((k, a or b) for k, a, b in ATTR.findall(attrs)), clean(cell))
             for attrs, cell in re.findall(r"<t[hd]\b([^>]*)>(.*?)</t[hd]\s*>", row, re.I | re.S)]
            for row in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>", table, re.I | re.S)
        ]
    raise SourceError("未找到预期数据表")


def number(text, allow_missing=False):
    cleaned = text.replace(",", "").replace("−", "-")
    if allow_missing and cleaned in {"-", "—", "–", "(1)", "(2)", "N/A", ""}:
        return None
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:\s*\(\d+\))?", cleaned):
        raise SourceError("数据源数值格式异常")
    return float(cleaned.split("(")[0].strip())
