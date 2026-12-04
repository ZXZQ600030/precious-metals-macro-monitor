"""BLS series and source-published release times distributed by FRED."""
import csv
import io
import re
from datetime import date, datetime, timedelta
from functools import lru_cache
from threading import Lock
from zoneinfo import ZoneInfo

from .common import ET, MONTH, SourceError, clean, instant, iso, month_number, previous_month, request

FRED = "https://fred.stlouisfed.org"
SERIES = FRED + "/graph/fredgraph.csv?id=PAYEMS%2CCPIAUCSL%2CCPIAUCNS"
RELEASE_IDS = {"nfp": 50, "cpi": 10}
CENTRAL = ZoneInfo("America/Chicago")
COLUMNS = {"PAYEMS", "CPIAUCSL", "CPIAUCNS"}
SERIES_LOCK = Lock()


def read_fred(url):
    return request(url, timeout=30, default_agent=True)


@lru_cache(maxsize=4)
def cached_series(minute):
    markup, _ = read_fred(SERIES)
    return series_rows(markup)


def series_for_minute(minute):
    with SERIES_LOCK:
        return cached_series(minute)


def series_rows(markup):
    reader = csv.DictReader(io.StringIO(markup))
    if set(reader.fieldnames or ()) != COLUMNS | {"observation_date"}:
        raise SourceError("FRED 返回了不同的宏观序列")
    parsed = {}
    for row in reader:
        day = date.fromisoformat(row["observation_date"])
        if day.day != 1:
            raise SourceError("FRED 宏观数据频率与月度口径不符")
        parsed[day.isoformat()[:7]] = {key: float(row[key]) for key in COLUMNS
                                      if row[key] not in {"", ".", "-"}}
    if not parsed:
        raise SourceError("FRED 宏观序列为空")
    return parsed


def observed_period(rows, column, now):
    current_month = now.astimezone(ET).strftime("%Y-%m")
    return max(period for period, columns in rows.items() if column in columns and period < current_month)


def release_time(previous, period, calendar, now):
    if previous.get("period") == period and previous.get("published_at"):
        return previous["published_at"]
    eligible = [event["scheduled_at"] for event in calendar.get("events", [])
                if event.get("period") == period and instant(event["scheduled_at"]) <= now]
    return max(eligible) if eligible else None


def payroll(rows, now, previous, calendar):
    period = observed_period(rows, "PAYEMS", now)
    prior_period = previous_month(period)
    prior = rows[prior_period]["PAYEMS"]
    current = round((rows[period]["PAYEMS"] - prior) / 10, 2)
    base = rows.get(previous_month(prior_period), {}).get("PAYEMS")
    prior_change = round((prior - base) / 10, 2) if base is not None else None
    old_value = previous.get("prior") if previous.get("period") == period else previous.get("value")
    revised = previous.get("period") in (period, prior_period) and old_value is not None and (
        (previous.get("period") == period and previous.get("prior_revised", False))
        or (prior_change is not None and old_value != prior_change)
    )
    return {"value": current, "prior": prior_change, "prior_revised": revised,
            "period": period, "prior_period": prior_period, "unit": "万人",
            "published_at": release_time(previous, period, calendar, now),
            "source_name": "FRED · BLS 非农", "source_url": FRED + "/series/PAYEMS",
            "detail_url": SERIES}


def ratio(rows, column, period, base_period):
    value = rows.get(period, {}).get(column)
    base = rows.get(base_period, {}).get(column)
    return round(100 * (value / base - 1), 1) if value is not None and base else None


def last_year(period):
    return f"{int(period[:4]) - 1:04d}{period[4:]}"


def inflation(rows, now, previous, calendar):
    period = observed_period(rows, "CPIAUCSL", now)
    prior = previous_month(period)
    base = last_year(period)
    yoy = ratio(rows, "CPIAUCNS", period, base)
    note = None
    if yoy is None:
        note = (f"{base} 基期指数缺失" if "CPIAUCNS" in rows[period]
                else "FRED 尚无本期未季调整体 CPI 指数")
    return {"value": yoy, "period": period, "prior_period": prior, "unit": "%",
            "mom": ratio(rows, "CPIAUCSL", period, prior),
            "prior": ratio(rows, "CPIAUCNS", prior, last_year(prior)),
            "prior_mom": ratio(rows, "CPIAUCSL", prior, previous_month(prior)),
            "published_at": release_time(previous, period, calendar, now),
            "source_name": "FRED · BLS 整体 CPI", "source_url": FRED + "/series/CPIAUCNS",
            "detail_url": FRED + "/series/CPIAUCSL",
            "status": "partial" if yoy is None else "official",
            "note": note}


def calendar_url(kind, year):
    return f"{FRED}/releases/calendar?rid={RELEASE_IDS[kind]}&y={year}&view=year"


def release_instants(markup, kind):
    if "All times are US Central Time" not in markup:
        raise SourceError("FRED 公布日历缺少时区说明")
    rid = RELEASE_IDS[kind]
    dates = []
    for match in re.finditer(
        rf'<span[^>]*>\w+ ({MONTH}) (\d{{1,2}}), (20\d{{2}})</span>'
        rf'(?:(?!</tr>).)*</tr>\s*<tr[^>]*>\s*<td[^>]*>\s*(\d{{1,2}}):(\d{{2}})\s*([ap]m)'
        rf'\s*</td>\s*<td[^>]*>\s*<a href="/release\?rid={rid}">',
        markup, re.I | re.S,
    ):
        month, day, year, hour, minute, ampm = match.groups()
        local = datetime(int(year), month_number(month), int(day), int(hour) % 12 + 12 * (ampm.lower() == "pm"),
                         int(minute), tzinfo=CENTRAL)
        dates.append(iso(local))
    if not dates and "No release dates are available for the selected options." not in clean(markup):
        raise SourceError("FRED 公布日历格式异常")
    return dates


def calendar(kind, now, previous, read=read_fred):
    today = now.astimezone(ET).date()
    year = today.year
    dates = set()
    for y in (year, year + 1) if today.month >= 11 else (year,):
        markup, _ = read(calendar_url(kind, y))
        dates.update(release_instants(markup, kind))
    official_periods = previous.get("bls_periods", previous.get("events", []))
    recent_bls = [item for item in official_periods
                  if item.get("period") and instant(item["scheduled_at"]) >= now - timedelta(days=70)]
    by_date = {item["scheduled_at"]: item["period"] for item in recent_bls}
    release_months = {instant(when).astimezone(ET).strftime("%Y-%m") for when in dates}
    events = [{"period": by_date.get(when), "scheduled_at": when} for when in dates
              if instant(when) >= now - timedelta(days=70)]
    for when, period in by_date.items():
        month = instant(when).astimezone(ET).strftime("%Y-%m")
        if when not in dates and month not in release_months and instant(when) >= now - timedelta(days=7):
            events.append({"period": period, "scheduled_at": when, "cached_bls_date": True})
    if not events:
        raise SourceError("FRED 当前没有可核验的公布日历")
    last_bls_check = previous.get("bls_calendar_fetched_at")
    if "bls_periods" not in previous:
        last_bls_check = previous.get("fetched_at")
    return {"events": sorted(events, key=lambda event: event["scheduled_at"]), "bls_periods": recent_bls,
            "bls_calendar_fetched_at": last_bls_check,
            "source_name": "FRED · BLS 公布日历", "source_url": calendar_url(kind, year)}
