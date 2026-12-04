"""Periodic collection and atomic latest-snapshot publishing."""
import argparse
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event

from . import bls, fed, macro_fred, metals
from .common import SourceError, UTC, instant, iso

DEFAULT = Path(__file__).resolve().parents[1] / "site" / "data" / "snapshot.json"
SOURCES = {
    "xau": ("国际现货黄金", metals.STANDARD_LABEL, metals.STANDARD + "/market-data", "美元 / 金衡盎司"),
    "xag": ("国际现货白银", metals.STANDARD_LABEL, metals.STANDARD + "/market-data", "美元 / 金衡盎司"),
    "au9999": ("中国现货黄金", "上海黄金交易所", metals.SGE, "人民币 / 克"),
    "ag9999": ("中国现货白银", "上海黄金交易所", metals.SGE, "人民币 / 千克"),
    "rate": ("联邦基金目标利率", "美联储 · FRED", fed.FRED, "%"),
    "fomc": ("下次 FOMC 议息会议", "美联储 · FOMC 日历", fed.CALENDAR, None),
    "nfp": ("最新非农就业", "BLS · 就业形势", bls.NFP, "万人"),
    "nfp_next": ("下次非农公布", "BLS · 就业公布日历", bls.SCHEDULES["nfp"], None),
    "cpi": ("最新消费者价格指数", "BLS · 消费者价格指数", bls.CPI, "%"),
    "cpi_next": ("下次 CPI 公布", "BLS · CPI 公布日历", bls.SCHEDULES["cpi"], None),
}
GROUPS = {
    "xau": 9, "xag": 9, "rate": 55, "fomc": 55, "nfp": 55, "nfp_next": 55,
    "cpi": 55, "cpi_next": 55,
}
SOURCE_ERRORS = (OSError, ValueError, KeyError, TypeError, StopIteration, IndexError, AttributeError, OverflowError)


def empty(indicator):
    name, source, url, unit = SOURCES[indicator]
    return {"id": indicator, "name": name, "value": None, "unit": unit, "period": None,
            "source_name": source, "source_url": url, "source_updated_at": None, "published_at": None,
            "fetched_at": None, "checked_at": None, "scheduled_at": None, "delay": None,
            "status": "unavailable", "failures": 0, "retry_at": None}


def read_snapshot(path):
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(content, dict) and content.get("schema_version") == 1
                and isinstance(content.get("indicators"), dict)):
            return content
    except (FileNotFoundError, ValueError, OSError):
        pass
    return {"schema_version": 1, "generated_at": None, "indicators": {}}


def write_snapshot(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temp:
        try:
            json.dump(content, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def minutes_to_event(record, now):
    scheduled = instant(record.get("scheduled_at"))
    return (scheduled - now).total_seconds() / 60 if scheduled else float("inf")


def cadence(key, all_records, now):
    event_id = {"rate": "fomc", "nfp": "nfp_next", "cpi": "cpi_next"}.get(key)
    if event_id:
        event = all_records[event_id]
        nearby = minutes_to_event(event, now)
        previous = instant(event.get("last_scheduled_at"))
        if -70 <= nearby <= 25 or (previous and timedelta() <= now - previous <= timedelta(minutes=70)):
            return 4
    return GROUPS[key]


def due(record, now, minutes):
    previous = instant(record.get("checked_at"))
    retry = instant(record.get("retry_at"))
    return (retry is None or retry <= now) and (
        previous is None or now - previous >= timedelta(minutes=minutes)
    )


def fetch(key, now, record, records=None):
    if key in ("xau", "xag"):
        symbol = key.upper()
        try:
            return metals.standard_spot(symbol, now, record)
        except SOURCE_ERRORS as primary_error:
            if getattr(primary_error, "retry_after", None):
                raise
            try:
                return metals.international(symbol, now, record)
            except SOURCE_ERRORS as fallback_error:
                if key == "xag" or getattr(fallback_error, "retry_after", None):
                    raise
                try:
                    return metals.xaus_quote("XAU", now, record)
                except SOURCE_ERRORS:
                    raise fallback_error from primary_error
    if key == "rate":
        return fed.policy(now, record)
    if key == "fomc":
        return {"events": fed.meetings(now)}
    if os.environ.get("MONITOR_MACRO_SOURCE") == "fred":
        if key in ("nfp", "cpi"):
            rows = macro_fred.series_for_minute(int(now.timestamp()) // 60)
            adapter = macro_fred.payroll if key == "nfp" else macro_fred.inflation
            return adapter(rows, now, record, (records or {}).get(f"{key}_next", {}))
        return macro_fred.calendar(key.removesuffix("_next"), now, record)
    if key == "nfp":
        return bls.payroll(now, record)
    if key == "cpi":
        return bls.inflation(now, record)
    return {"events": bls.calendar(key.removesuffix("_next"))}


def update(key, previous, now, loader, clock=None):
    try:
        fields = loader(key, now, previous)
        completed = clock() if clock else now
        period = fields.get("period")
        if key in ("nfp", "cpi") and period and previous.get("period") and period < previous["period"]:
            raise SourceError("宏观数据所属月回退")
        published = instant(fields.get("published_at"))
        old_publication = instant(previous.get("published_at"))
        if published and (published > completed or (old_publication and published < old_publication)):
            raise SourceError("新闻稿公布时间超前或数据源回退")
        # Each source authoritatively sets its own observation and publication times.
        return {**empty(key), **fields, "status": fields.get("status", "official"),
                "fetched_at": iso(completed), "checked_at": iso(completed)}
    except SOURCE_ERRORS as exc:
        completed = clock() if clock else now
        failures = previous["failures"] + 1
        cooldown = getattr(exc, "retry_after", None) or min(90, 5 * 2 ** min(failures - 1, 5)) * 60
        message = str(exc) if isinstance(exc, SourceError) else f"{type(exc).__name__} · 访问或解析失败"
        print(f"{key}: {message}", flush=True)
        return {**previous, "status": "error", "checked_at": iso(completed), "failures": failures,
                "error": message, "retry_at": iso(completed + timedelta(seconds=cooldown))}


def resolve_events(records, old, now):
    for key in ("nfp", "cpi"):
        next_id = f"{key}_next"
        record = records[next_id]
        published_period = records[key].get("period") or ""
        events = record.get("events", [])
        prior = old.get(next_id, {})
        past_unknown = prior.get("unknown_event_consumed")
        if published_period > (old.get(key, {}).get("period") or ""):
            unknown_dates = [event["scheduled_at"] for event in events if not event.get("period")
                             and instant(event["scheduled_at"]) <= now]
            if unknown_dates:
                past_unknown = max([past_unknown or "", *unknown_dates])
        if past_unknown:
            record["unknown_event_consumed"] = past_unknown
        candidates = [event for event in events if (event.get("period") or "") > published_period
                      or (not event.get("period")
                          and event["scheduled_at"] > (past_unknown or records[key].get("published_at") or "")
                          and (instant(event["scheduled_at"]) > now or event["scheduled_at"] == prior.get("scheduled_at")))]
        if (prior.get("period") and prior["period"] > published_period and prior.get("scheduled_at")
                and instant(prior["scheduled_at"]) <= now
                and all(e["period"] != prior["period"] for e in events)):
            candidates.insert(0, {k: prior[k] for k in ("period", "scheduled_at")})
        candidates.sort(key=lambda event: event["scheduled_at"])
        record["period"] = record["value"] = candidates[0].get("period") if candidates else None
        record["scheduled_at"] = candidates[0]["scheduled_at"] if candidates else None
        record["waiting"] = bool(candidates and instant(record["scheduled_at"]) <= now)
        record["cached_bls_date"] = bool(candidates and candidates[0].get("cached_bls_date"))
    record = records["fomc"]
    events = record.get("events", [])
    recent = [event["scheduled_at"] for event in events if instant(event["scheduled_at"]) <= now]
    previous = old.get("fomc", {})
    for when in (previous.get("scheduled_at"), previous.get("last_scheduled_at")):
        if when and instant(when) <= now:
            recent.append(when)
    if recent:
        record["last_scheduled_at"] = max(recent)
    next_event = next((event for event in events if instant(event["scheduled_at"]) > now), None)
    if next_event:
        record.update(next_event)
    else:
        record.update(value=None, scheduled_at=None)


def collect(path, now=None, loader=fetch, recheck_timeouts=False):
    clock = (lambda: datetime.now(UTC)) if now is None else None
    now = clock() if clock else now
    snapshot = read_snapshot(path)
    old = snapshot["indicators"]
    records = {key: {**empty(key), **old.get(key, {})} for key in SOURCES}
    for key, symbol in (("au9999", "Au99.99"), ("ag9999", "Ag99.99")):
        records[key] = {**empty(key), **metals.domestic(symbol)}
    if loader is fetch and os.environ.get("MONITOR_MACRO_SOURCE") == "fred":
        for key in ("nfp", "nfp_next", "cpi", "cpi_next"):
            record = records[key]
            if not record.get("source_url", "").startswith(macro_fred.FRED) and record.get("macro_mode") != "fred":
                record["retry_at"] = None
                record["checked_at"] = None
                record["macro_mode"] = "fred"
    if recheck_timeouts:
        for record in records.values():
            if (record.get("error") or "").startswith("TimeoutError"):
                record["retry_at"] = None
                record["checked_at"] = None
    if loader is fetch:
        baseline = dict(records)
        def loader(key, when, last):
            return fetch(key, when, last, baseline)
    parked = set()
    if metals.weekend_closed(now):
        for key in ("xau", "xag"):
            if records[key]["value"] is not None:
                records[key]["status"] = "closed"
                parked.add(key)
    targets = [key for key in GROUPS if key not in parked and due(records[key], now, cadence(key, records, now))]
    with ThreadPoolExecutor(max_workers=5) as pool:
        pending = {key: pool.submit(update, key, records[key], now, loader, clock) for key in targets}
        for key, result in pending.items():
            records[key] = result.result()
    generated = clock() if clock else now
    resolve_events(records, old, generated)
    if not targets and records == old:
        return snapshot
    payload = {"schema_version": 1, "generated_at": iso(generated), "indicators": records}
    write_snapshot(path, payload)
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path(os.environ.get("MONITOR_SNAPSHOT", DEFAULT)))
    parser.add_argument("--watch", action="store_true", help="在本机持续按节流规则检查")
    parser.add_argument("--recheck-timeouts", action="store_true", help="立即重试一次传输超时，仍遵守源站限流")
    args = parser.parse_args()
    recheck_timeouts = args.recheck_timeouts
    while True:
        started = time.monotonic()
        result = collect(args.snapshot, recheck_timeouts=recheck_timeouts)
        recheck_timeouts = False
        records = result["indicators"]
        print(f"{result['generated_at']} · {len(records)} 个指标 · "
              f"{sum(r['status'] == 'error' for r in records.values())} 个源异常", flush=True)
        if not args.watch:
            break
        Event().wait(max(1, 60 - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
