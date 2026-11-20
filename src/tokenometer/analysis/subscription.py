"""Subscription figures per calendar month (Pflichtenheft §6.7, P3.2).

All money values are USD internally (like every cost in the tool); the display converts with
config.usd_rate. The subscription price may be entered in USD or in the display currency.

Per month:
  leverage           = API value / subscription price
  usd_per_mtok       = subscription price / (total tokens / 10^6)
  forecast_*         = value so far / elapsed days x days of month   (current month only, "forecast";
                       both in real time, so March and October have 30 23/24 and 31 1/24 days)
  traffic_light      = API value / reference: green < 50 %, yellow 50-100 %, red > 100 %
                       reference = plan_limits.monthly_usd if set, else the subscription price
  labor_value        = presence hours x hourly_rate (hourly_rate in display currency)
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timezone, tzinfo
from typing import Any


def price_in_usd(subscription: dict[str, Any], currency: str, usd_rate: float) -> float | None:
    """Subscription price in USD; None if not set or not convertible."""
    price = subscription.get("monthly_price")
    if not isinstance(price, (int, float)) or isinstance(price, bool):
        return None
    sub_cur = (subscription.get("currency") or "USD").upper()
    if sub_cur == "USD":
        return float(price)
    if sub_cur == (currency or "USD").upper() and usd_rate > 0:
        return float(price) / usd_rate
    return None


def traffic_light(ratio: float | None) -> str | None:
    if ratio is None:
        return None
    if ratio < 0.5:
        return "green"
    if ratio <= 1.0:
        return "yellow"
    return "red"


def _month_start(key: str) -> date:
    year, month = key.split("-")
    return date(int(year), int(month), 1)


def month_metrics(rows: list[dict[str, Any]], config: dict[str, Any], now: datetime, tz: tzinfo) -> dict[str, Any]:
    """rows: monthly rows of Analyzer.summarize("month"); now: aware datetime ("today")."""
    sub = config.get("subscription") or {}
    currency = config.get("currency") or "USD"
    usd_rate = float(config.get("usd_rate") or 1.0)
    price_usd = price_in_usd(sub, currency, usd_rate)
    limits = config.get("plan_limits") or {}
    limit_usd = limits.get("monthly_usd") if isinstance(limits.get("monthly_usd"), (int, float)) else None
    since = None
    if isinstance(sub.get("since"), str):
        try:
            since = date.fromisoformat(sub["since"])
        except ValueError:
            since = None
    hourly = config.get("hourly_rate")
    hourly = float(hourly) if isinstance(hourly, (int, float)) and not isinstance(hourly, bool) else None

    local_now = now.astimezone(tz)
    months = []
    for r in rows:
        start = _month_start(r["key"])
        days = calendar.monthrange(start.year, start.month)[1]
        current = (local_now.year, local_now.month) == (start.year, start.month)
        elapsed = month_length = None
        if current:
            # real time, not wall-clock time: the month of the change to summer time has 23 hours less
            # (aware datetimes with the same tzinfo subtract as wall clocks, hence the detour via UTC)
            begin = datetime(start.year, start.month, 1, tzinfo=tz).astimezone(timezone.utc)
            following = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
            end = datetime(*following, 1, tzinfo=tz).astimezone(timezone.utc)
            elapsed = (now.astimezone(timezone.utc) - begin).total_seconds() / 86400
            month_length = (end - begin).total_seconds() / 86400
        active = price_usd is not None and (since is None or (start.year, start.month) >= (since.year, since.month))
        api = r["cost_usd"]
        tokens = r["total_tokens"]
        m: dict[str, Any] = {
            "month": r["key"], "api_usd": api, "total_tokens": tokens, "current": current,
            "days_in_month": days, "elapsed_days": None if elapsed is None else round(elapsed, 6),
            "subscription_active": active,
            "leverage": None, "usd_per_mtok": None,
            "forecast_api_usd": None, "forecast_total_tokens": None, "forecast_leverage": None,
            "reference": None, "reference_usd": None, "ratio": None, "traffic_light": None,
            "presence_hours": round((r.get("presence_seconds") or 0) / 3600, 6),
            "labor_value": None,
        }
        if current and elapsed and elapsed > 0:
            m["forecast_api_usd"] = round(api / elapsed * month_length, 6)
            m["forecast_total_tokens"] = int(round(tokens / elapsed * month_length))
        if active:
            m["leverage"] = round(api / price_usd, 6) if price_usd else None
            m["usd_per_mtok"] = round(price_usd / (tokens / 1e6), 6) if tokens else None
            if m["forecast_api_usd"] is not None and price_usd:
                m["forecast_leverage"] = round(m["forecast_api_usd"] / price_usd, 6)
        ref, ref_name = (limit_usd, "plan_limit") if limit_usd else ((price_usd, "subscription") if active else (None, None))
        if ref:
            m["reference"], m["reference_usd"] = ref_name, ref
            m["ratio"] = round(api / ref, 6)
            m["traffic_light"] = traffic_light(api / ref)
        if hourly is not None:
            m["labor_value"] = round(m["presence_hours"] * hourly, 6)
        months.append(m)
    return {
        "plan": sub.get("plan"),
        "monthly_price": sub.get("monthly_price"),
        "price_currency": (sub.get("currency") or "USD").upper(),
        "monthly_price_usd": None if price_usd is None else round(price_usd, 6),
        "price_convertible": price_usd is not None or not isinstance(sub.get("monthly_price"), (int, float)),
        "since": sub.get("since"),
        "plan_limit_usd": limit_usd,
        "hourly_rate": hourly,
        "display_currency": currency,
        "usd_rate": usd_rate,
        "months": months,
    }
