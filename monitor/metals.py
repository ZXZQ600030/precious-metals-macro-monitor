"""International spot feeds and exchange authorization state."""
from datetime import date, timedelta
from math import isfinite

from .common import ET, SourceError, get_json, instant, iso

GOLD = "https://api.gold-api.com/price/"
XAUS = "https://xaus.com/api/v1/spot?compact=1"
STANDARD = "https://standardbullion.com"
STANDARD_HISTORY = STANDARD + "/api/v1/market/history"
STANDARD_LABEL = "Data by Standard Bullion"
STANDARD_UNIT = "USD per troy ounce"
SGE = "https://www.sge.com.cn/sjzx/quotation_daily_new"


def weekend_closed(now):
    local = now.astimezone(ET)
    weekday, hour = local.weekday(), local.hour
    return weekday == 5 or (weekday == 4 and hour >= 17) or (weekday == 6 and hour < 18)


def standard_points(symbol, window, grain, get):
    url = f"{STANDARD_HISTORY}?metal={symbol}&range={window}"
    series = get(url)
    if (series.get("source") != "Standard Bullion" or series.get("metal") != symbol
            or series.get("unit") != STANDARD_UNIT or series.get("grain") != grain):
        raise SourceError("国际现货序列的来源、品种、单位或频率不符")
    return series["points"]


def standard_close(symbol, quote_day, get):
    closes = []
    for row in standard_points(symbol, "1y", "daily", get):
        stamp = instant(row.get("t"))
        if not stamp or (stamp.hour, stamp.minute, stamp.second) != (0, 0, 0):
            continue
        day = stamp.date()
        price = row.get("price")
        # Saturday carry and the short Sunday reopening are outside the
        # supplier's regular weekday close comparison.
        if 0 < (quote_day - day).days <= 7 and day.weekday() < 5 and valid_price(price):
            closes.append((day, price))
    if not closes:
        raise SourceError("没有可验证的同源前一工作日收盘")
    return max(closes)


def standard_spot(symbol, now, previous, get=get_json):
    ticks = standard_points(symbol, "24h", "tick", get)
    usable = []
    for row in ticks:
        stamp, price = instant(row.get("t")), row.get("price")
        if stamp and stamp <= now and valid_price(price):
            usable.append((stamp, price))
    if not usable:
        raise SourceError("现货采样没有有效报价")
    stamp, price = max(usable)
    fields = quote(price, stamp, now, previous, STANDARD_LABEL, STANDARD + "/market-data")
    fields["sample_minutes"] = 15
    fields["detail_url"] = f"{STANDARD_HISTORY}?metal={symbol}&range=24h"
    fields["delay"] = "15 分钟采样；另有采集调度延迟"
    quote_day = instant(fields["source_updated_at"]).date()
    retry = instant(previous.get("close_retry_at"))
    if previous.get("source_name") == STANDARD_LABEL and previous.get("close_lookup_day") == quote_day.isoformat():
        day, close = date.fromisoformat(previous["close_date"]), previous["previous_close"]
    elif previous.get("source_name") == STANDARD_LABEL and retry and now < retry:
        fields["close_retry_at"] = previous["close_retry_at"]
        return fields
    else:
        try:
            day, close = standard_close(symbol, quote_day, get)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            delay = getattr(error, "retry_after", None) or 1800
            fields["close_retry_at"] = iso(now + timedelta(seconds=delay))
            return fields
    change = fields["value"] - close
    fields.update(previous_close=close, close_date=day.isoformat(), close_lookup_day=quote_day.isoformat(),
                  change=round(change, 6), change_pct=round(100 * change / close, 6),
                  close_url=f"{STANDARD_HISTORY}?metal={symbol}&range=1y")
    return fields


def valid_price(price):
    return (not isinstance(price, bool) and isinstance(price, (int, float))
            and isfinite(price) and price > 0)


def international(symbol, now, previous, get=get_json):
    raw = get(GOLD + symbol)
    if raw.get("symbol") != symbol or raw.get("currency") != "USD":
        raise SourceError("现货代码或币种不符")
    updated = instant(raw.get("updatedAt"))
    return quote(raw.get("price"), updated, now, previous, "Gold API", GOLD + symbol)


def xaus_quote(symbol, now, previous, get=get_json):
    raw = get(XAUS)
    state = raw["data_state"]
    if state["status"] != "fresh":
        raise SourceError("备用源仅返回缓存")
    if raw["xau"]["currency"] != "USD" or raw["xau"]["unit"] not in ("oz", "troy_oz"):
        raise SourceError("备用现货单位不符")
    # The endpoint exposes a gold-specific observation time and no separate silver time.
    if symbol == "XAG":
        raise SourceError("备用白银缺少可验证的独立报价时间")
    return quote(raw["spot_usd_oz"], instant(raw["price_as_of"]), now, previous, "XAUS", XAUS)


def quote(price, stamp, now, previous, source, url):
    if not valid_price(price):
        raise SourceError("无有效正数报价")
    if not stamp or stamp > now + timedelta(minutes=2):
        raise SourceError("报价时间缺失或超前")
    old_stamp = instant(previous.get("source_updated_at"))
    if old_stamp and stamp < old_stamp and previous.get("source_name") == source:
        raise SourceError("行情源返回较旧报价")
    closed = weekend_closed(now)
    fields = {"value": price, "source_updated_at": iso(stamp), "source_name": source,
              "source_url": url, "unit": "美元 / 金衡盎司", "change": None, "change_pct": None,
              "status": "closed" if closed else "delayed", "delay": "供应商延迟未公布"}
    if closed and old_stamp and previous.get("value") is not None:
        fields["value"] = previous["value"]
        fields["source_updated_at"] = previous["source_updated_at"]
        fields["source_name"] = previous["source_name"]
        fields["source_url"] = previous["source_url"]
    if not closed and now - stamp > timedelta(minutes=35):
        # Daily maintenance and exchange holidays lack a calendar in the public feed.
        fields["status"] = "stale"
    return fields


def domestic(symbol):
    return {"value": None, "unit": {"Au99.99": "人民币 / 克", "Ag99.99": "人民币 / 千克"}[symbol],
            "source_name": "上海黄金交易所 · 官方查阅", "source_url": SGE, "status": "unlicensed",
            "delay": None, "note": "免费自动展示授权未确认 · 可查阅上金所官方行情"}
