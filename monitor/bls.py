"""Official BLS releases, archive and per-series schedule."""
import re
from datetime import date, datetime
from urllib.parse import urljoin

from .common import (
    ET, MONTH, SourceError, clean, et_time, month_number, number, period_key,
    previous_month, request, table_rows,
)

ROOT = "https://www.bls.gov"
NFP = ROOT + "/news.release/empsit.nr0.htm"
NFP_TABLE = ROOT + "/news.release/empsit.t17.htm"
CPI = ROOT + "/news.release/cpi.nr0.htm"
CPI_ARCHIVE = ROOT + "/bls/news-release/cpi.htm"
SCHEDULES = {
    "nfp": ROOT + "/schedule/news_release/empsit.htm",
    "cpi": ROOT + "/schedule/news_release/cpi.htm",
}


def release_header(markup, title):
    blocks = re.findall(r"<pre\b[^>]*>(.*?)</pre\s*>", markup, re.I | re.S)
    for block in blocks:
        body = clean(block)
        period = re.search(rf"{title}\s*[-–—]\s*({MONTH})\s+(20\d{{2}})\b", body, re.I)
        if not period:
            continue
        header = re.search(
            rf"embargoed until\s*(?:USDL-[\d-]+\s*)?(\d{{1,2}}):(\d{{2}})\s*([ap])\.?m\.?\s*"
            rf"(?:\((?:ET|EST|EDT)\)|(?:ET|EST|EDT))\s*\w+[,]?\s+({MONTH})\s+(\d{{1,2}}),\s+(20\d{{2}})",
            body, re.I,
        )
        if not header:
            raise SourceError("新闻稿的官方公布时间无法解析")
        hour, minute, ampm, month, day, year = header.groups()
        local_date = date(int(year), month_number(month), int(day))
        hour = int(hour) % 12 + (12 if ampm.lower() == "p" else 0)
        return period_key(period[2], period[1]), et_time(local_date, hour, int(minute)), body
    raise SourceError("未找到预期的 BLS 新闻稿")


def payroll_table(markup, period):
    rows = table_rows(markup, id="ces_table1")
    header = {attr.get("id"): text for attr, text in rows[1]}
    season = next(attr["id"] for attr, text in rows[0] if text == "Seasonally adjusted")
    row = next(row for row in rows if row and row[0][1] == "Total nonfarm")
    levels = {}
    for attr, text in row[1:]:
        labels = attr["headers"].split()
        if season not in labels:
            continue
        label = header.get(labels[-1], "")
        match = re.match(r"([A-Za-z.]+)\s+(20\d{2})\b", label)
        if match:
            levels[period_key(match[2], match[1])] = number(text, allow_missing=True)
    current, previous, before = (levels.get(p) for p in
                                 (period, previous_month(period), previous_month(previous_month(period))))
    return (round((current - previous) / 10, 2) if current is not None and previous is not None else None,
            round((previous - before) / 10, 2) if previous is not None and before is not None else None)


def payroll(now, previous, read=request):
    markup, _ = read(NFP)
    period, published, body = release_header(markup, "THE EMPLOYMENT SITUATION")
    table, _ = read(NFP_TABLE)
    current, prior = payroll_table(table, period)
    if current is None:
        raise SourceError("BLS 最新稿与配套就业表的月份未同步")
    old_period = previous_month(period)
    revised = any(
        month_number(match[1]) == int(old_period[-2:]) and number(match[2]) != number(match[3])
        for match in re.finditer(
            rf"(?:for|in) ({MONTH})\s+(?:was\s+)?revised(?:\s+(?:up|down))?[^.;]{{0,120}}?"
            r"from\s+([+−-]?[\d,]+)\s+to\s+([+−-]?[\d,]+)", body, re.I
        )
    )
    if previous.get("period") == old_period and prior is not None:
        revised = revised or (previous.get("value") is not None and previous["value"] != prior)
    if previous.get("period") == period:
        revised = revised or previous.get("prior_revised", False)
    return {"value": current, "unit": "万人", "period": period, "published_at": published,
            "prior": prior, "prior_period": old_period, "prior_revised": revised,
            "source_name": "BLS · 就业形势", "source_url": NFP, "detail_url": NFP_TABLE}


def cpi_table(markup, period):
    rows = table_rows(markup, id="cpi_pressa")
    header = {attr.get("id"): text for attr, text in rows[1]}
    row = next(row for row in rows if row and row[0][0].get("id") == "cpi_pressa.r.1")
    annual_col = next(attr["id"] for attr, text in rows[0] if re.search(r"12\s*-\s*mos", text, re.I))
    annual, monthly = None, {}
    for attr, text in row[1:]:
        links = attr["headers"].split()
        if annual_col in links:
            annual = number(text, allow_missing=True)
            continue
        match = re.match(r"([A-Za-z.]+)\s+(20\d{2})\b", header.get(links[-1], ""))
        if match:
            monthly[period_key(match[2], match[1])] = number(text, allow_missing=True)
    if period not in monthly:
        raise SourceError("CPI 表 A 与新闻稿的月份不一致")
    return annual, monthly[period], monthly.get(previous_month(period))


def inflation(now, previous, read=request):
    markup, _ = read(CPI)
    period, published, _ = release_header(markup, "CONSUMER PRICE INDEX")
    yoy, mom, prior_mom = cpi_table(markup, period)
    old_period = previous_month(period)
    prior_yoy = None
    archive_url = None
    if previous.get("period") == old_period:
        prior_yoy = previous.get("value")
        archive_url = previous.get("period_archive")
    if previous.get("period") == period and previous.get("prior_archive"):
        prior_yoy = previous.get("prior")
        archive_url = previous["prior_archive"]
    archive_problem = False
    if not archive_url:
        try:
            index, _ = read(CPI_ARCHIVE)
            year, month = map(int, old_period.split("-"))
            for href, archive_month, archive_year in re.findall(
                rf'<a\s+href="(/news\.release/archives/cpi_\d{{8}}\.htm)"[^>]*>\s*({MONTH})\s+(20\d{{2}})\s+Consumer Price Index',
                index, re.I,
            ):
                if int(archive_year) == year and month_number(archive_month) == month:
                    candidate = urljoin(ROOT, href)
                    archived, _ = read(candidate)
                    verified_period, _, _ = release_header(archived, "CONSUMER PRICE INDEX")
                    if verified_period == old_period:
                        prior_yoy = cpi_table(archived, old_period)[0]
                        archive_url = candidate
                    break
        except (OSError, ValueError, KeyError, StopIteration):
            archive_problem = True
    return {"value": yoy, "unit": "%", "period": period, "published_at": published,
            "mom": mom, "prior": prior_yoy, "prior_mom": prior_mom, "prior_period": old_period,
            "prior_archive": archive_url, "archive_problem": archive_problem,
            "period_archive": urljoin(ROOT, "/news.release/archives/cpi_" +
                                      datetime.fromisoformat(published).astimezone(ET).strftime("%m%d%Y") + ".htm"),
            "source_name": "BLS · 消费者价格指数", "source_url": CPI,
            "status": "partial" if yoy is None or archive_problem else "official",
            "note": "BLS 未公布本期整体 CPI 同比" if yoy is None else None}


def calendar(kind, read=request):
    markup, _ = read(SCHEDULES[kind])
    rows = table_rows(markup, **{"class": "release-list"})
    events = {}
    for row in rows[1:]:
        if len(row) != 3:
            continue
        period, day, time = (cell[1] for cell in row)
        match = re.fullmatch(rf"({MONTH}) (20\d{{2}})", period, re.I)
        published = re.fullmatch(r"([A-Za-z.]+)\s+(\d{1,2}),\s+(20\d{2})", day)
        hour = re.fullmatch(r"(\d{1,2}):(\d{2})\s*(AM|PM)", time, re.I)
        if not (match and published and hour):
            continue
        key = period_key(match[2], match[1])
        date_et = date(int(published[3]), month_number(published[1]), int(published[2]))
        scheduled = et_time(date_et, int(hour[1]) % 12 + (12 if hour[3].upper() == "PM" else 0), int(hour[2]))
        if key in events and events[key] != scheduled:
            raise SourceError("BLS 对同一数据所属月公布了不同的日期")
        events[key] = scheduled
    if not events:
        raise SourceError("BLS 官方公布日历没有可解析的日期")
    return [{"period": period, "scheduled_at": when} for period, when in sorted(events.items())]
