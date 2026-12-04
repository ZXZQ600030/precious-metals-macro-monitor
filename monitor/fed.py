"""Federal Reserve calendar, policy releases and FRED target range observations."""
import csv
import io
import re
import xml.etree.ElementTree as ETXML
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

from .common import ET, MONTH, SourceError, clean, et_time, instant, iso, month_number, request

ROOT = "https://www.federalreserve.gov"
CALENDAR = ROOT + "/monetarypolicy/fomccalendars.htm"
RSS = ROOT + "/feeds/press_monetary.xml"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFEDTARL,DFEDTARU"
TIME_RULE = ROOT + "/newsevents/pressreleases/monetary20130313a.htm"


def timeseries(markup, today):
    observations = []
    for row in csv.DictReader(io.StringIO(markup)):
        observation = date.fromisoformat(row["observation_date"])
        if observation > today or not row.get("DFEDTARL") or not row.get("DFEDTARU"):
            continue
        low, high = float(row["DFEDTARL"]), float(row["DFEDTARU"])
        if not -2 <= low <= high <= 30:
            raise SourceError("联邦基金目标区间异常")
        observations.append((observation, (low, high)))
    if len(observations) < 2:
        raise SourceError("FRED 目标区间缺少完整的上下限")
    latest_day, rate_range = observations[-1]
    effective, prior = latest_day, None
    for day, rate in reversed(observations):
        if rate != rate_range:
            prior = rate
            break
        effective = day
    if prior is None:
        raise SourceError("FRED 没有返回历史调整记录")
    return latest_day, rate_range, effective, prior


def parse_rate(text):
    parts = text.split("-")
    if len(parts) == 1:
        return float(text)
    prefix, fraction = parts
    num, denom = fraction.split("/")
    return int(prefix) + int(num) / int(denom)


def implementation(markup):
    plain = clean(markup).replace("−", "-")
    active = re.search(
        rf"Effective ({MONTH}) (\d{{1,2}}), (20\d{{2}}), the Federal Open Market Committee directs the Desk",
        plain, re.I,
    )
    # Wording and fractional formatting are both used in official implementation notes.
    bound = r"(\d+(?:\.\d+|-\d+/\d+)?)"
    quote = re.search(
        rf"target range of\s+{bound}\s*(?:percent\s*)?(?:to|–|—)\s*{bound}\s*percent",
        plain, re.I,
    )
    if active and quote:
        low, high = (parse_rate(value) for value in quote.groups())
        if -2 <= low <= high <= 30:
            return date(int(active[3]), month_number(active[1]), int(active[2])), (low, high)
    raise SourceError("实施公告没有可核验的生效日期和目标区间")


def policy(now, previous, read=request):
    today = now.astimezone(ET).date()
    fred_error = None
    try:
        csv_text, _ = read(FRED)
        observed, rate, effective, prior = timeseries(csv_text, today)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        fred_error = exc
        observed = None
        current = previous.get("value")
        if not isinstance(current, list) or not previous.get("effective_date"):
            rate, effective, prior = None, None, None
        else:
            rate = tuple(current)
            effective = date.fromisoformat(previous["effective_date"])
            prior = previous.get("prior")

    published = previous.get("published_at")
    if effective is None or effective.isoformat() != previous.get("effective_date"):
        published = None
    source = previous.get("source_url") if published else FRED
    name = "美联储 · 实施公告" if published else "FRED · 目标利率区间"
    fed_verified = False
    announced_change = None
    try:
        feed, _ = read(RSS)
        entries = [entry for entry in ETXML.fromstring(feed).findall("./channel/item")
                   if "issues FOMC statement" in entry.findtext("title", "")]
        for entry in entries[:2]:
            link = entry.findtext("link", "")
            if not re.fullmatch(re.escape(ROOT) + r"/newsevents/pressreleases/monetary\d{8}a\.htm", link):
                continue
            publication = parsedate_to_datetime(entry.findtext("pubDate"))
            if publication > now:
                continue
            note_url = link[:-4] + "1.htm"
            note, _ = read(note_url)
            note_date, note_rate = implementation(note)
            if note_date > today:
                if announced_change is None and note_rate != rate:
                    announced_change = {"target": list(note_rate), "published_at": iso(publication),
                                        "effective_date": note_date.isoformat(), "source_url": note_url}
                continue
            fed_verified = True
            if rate is None or (note_date > effective and note_rate != rate):
                prior, rate, effective = rate, note_rate, note_date
            if note_date == effective and note_rate == rate:
                published, source, name = iso(publication), note_url, "美联储 · 实施公告"
                break
    except (OSError, ValueError, TypeError, ETXML.ParseError):
        if fred_error and not fed_verified:
            raise fred_error
    if rate is None or effective is None or (fred_error and not fed_verified):
        raise SourceError("官方目标区间暂不可核验")
    deltas = [round(bound - old, 4) for bound, old in zip(rate, prior)] if prior else None
    return {"value": list(rate), "unit": "%", "period": observed.isoformat() if observed else None,
            "prior": list(prior) if prior else None, "adjustment": deltas,
            "effective_date": effective.isoformat(), "published_at": published,
            "source_updated_at": published, "source_name": name, "source_url": source, "detail_url": FRED,
            "announced_change": announced_change,
            "status": "stale" if not fed_verified and observed and (today - observed).days > 3 else "official"}


def meeting_dates(markup):
    headings = list(re.finditer(r"(20\d{2}) FOMC Meetings", markup))
    all_dates = set()
    for i, match in enumerate(headings):
        year = int(match[1])
        end = headings[i + 1].start() if i + 1 < len(headings) else len(markup)
        part = markup[match.end():end]
        for month, days in re.findall(
            r'fomc-meeting__month\b[^>]*>(.*?)</div>\s*<div[^>]*fomc-meeting__date\b[^>]*>(.*?)</div>',
            part, re.I | re.S,
        ):
            label = clean(month)
            span = re.fullmatch(r"(\d{1,2})(?:\s*[-–—]\s*(\d{1,2}))?\s*\**", clean(days))
            # Combined month names are used for meetings that span a month boundary.
            month_parts = re.split(r"\s*[/–—-]\s*", label)
            if not span or not all(re.fullmatch(MONTH, part, re.I) for part in month_parts):
                continue
            start_month, end_month = month_number(month_parts[0]), month_number(month_parts[-1])
            start = date(year, start_month, int(span[1]))
            final = date(year + (end_month < start_month), end_month, int(span[2] or span[1]))
            if timedelta() <= final - start <= timedelta(days=3):
                all_dates.add((start, final))
        # Some next-year meetings are listed as a note pending inclusion in the table.
        for month, first_day, last_day, stated_year in re.findall(
            rf"two-day meeting is scheduled for ({MONTH})\s+(\d{{1,2}})\s*[-–]\s*(\d{{1,2}}),\s*(20\d{{2}})",
            clean(part), re.I,
        ):
            month_number_value = month_number(month)
            all_dates.add((date(int(stated_year), month_number_value, int(first_day)),
                           date(int(stated_year), month_number_value, int(last_day))))
    if not all_dates:
        raise SourceError("FOMC 日历中未找到会议日期")
    return sorted(all_dates)


def published_meeting_time(markup, day):
    rows = re.findall(r'<div class="panel border panel-unstyled col-xs-12 col-sm-12 col-md-12">\s*'
                      r'<div class="panel-body">\s*<div class="row">(.*?)</div>\s*</div>\s*</div>\s*</div>\s*</div>',
                      markup, re.I | re.S)
    for row in rows:
        text = clean(row)
        match = re.match(r"(\d{1,2}):(\d{2})\s*([ap])\.m\.\s+(?:FOMC Meeting|FOMC Statement)\b",
                         text, re.I)
        if match and re.search(rf"\b{day.day}$", text):
            return int(match[1]) % 12 + (12 if match[3].lower() == "p" else 0), int(match[2])
    return None


def meetings(now, read=request):
    markup, _ = read(CALENDAR)
    today = now.astimezone(ET).date()
    events = []
    for start, end in meeting_dates(markup):
        if end < today:
            continue
        url = ROOT + f"/newsevents/{end.strftime('%Y-%B').lower()}.htm"
        time = None
        if (end - today).days <= 46 and not events:
            try:
                monthly, _ = read(url)
                time = published_meeting_time(monthly, end)
            except (OSError, ValueError):
                pass
        scheduled = et_time(end, *(time or (14, 0)))
        if instant(scheduled) > now:
            events.append({"value": start.isoformat(), "end_date": end.isoformat(),
                           "scheduled_at": scheduled, "estimated": time is None,
                           "detail_url": url if time else TIME_RULE})
    if not events:
        raise SourceError("美联储尚无可确认的未来会议")
    return events
