"""International spot feeds and exchange authorization state."""
from datetime import timedelta
from math import isfinite

from .common import ET, SourceError, get_json, instant, iso

GOLD = "https://api.gold-api.com/price/"
XAUS = "https://xaus.com/api/v1/spot?compact=1"
SGE = "https://www.sge.com.cn/sjzx/quotation_daily_new"


def weekend_closed(now):
    local = now.astimezone(ET)
    weekday, hour = local.weekday(), local.hour
    return weekday == 5 or (weekday == 4 and hour >= 17) or (weekday == 6 and hour < 18)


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
    if (isinstance(price, bool) or not isinstance(price, (int, float))
            or not isfinite(price) or price <= 0):
        raise SourceError("无有效正数报价")
    if not stamp or stamp > now + timedelta(minutes=2):
        raise SourceError("报价时间缺失或超前")
    old_stamp = instant(previous.get("source_updated_at"))
    if old_stamp and stamp < old_stamp:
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
