#!/usr/bin/env python3
"""Build a `/build-commodity-curves` request from Databento futures settlements.

Given a product root from `products.json` (CL, NG, ...) and an as-of date,
reads two Databento responses for that product on that date, both queried
with the product's parent symbol (`CL.FUT`, stype_in `parent`) on its
dataset (`GLBX.MDP3`):

  * `definition` records: the outright futures (instrument_class `F`), each
    giving a delivery month (`maturity_year`, `maturity_month`) and its last
    trading time (`expiration`);
  * `statistics` records: the settlement price of each instrument
    (`stat_type` 3) for the trading session of the as-of date (`ts_ref`).

and writes a futures contract in the engine's `CommodityContractSpec` shape
(`id`, `pricing_calendar`, `pricing_holidays`, `months[]{month,
last_trade_date, price}`), alone or wrapped in a full
`POST /build-commodity-curves` request. A live month without a final
settlement on the date is listed without a price; nothing is filled or
carried forward here (the engine fills such months with the request's
`interpolation`, or refuses).

Saved responses are JSON lines (Databento's `json` encoding, one record per
line) and are read with the standard library only. The `databento` package
is imported only by the live paths (`--download`, `--estimate-cost`), which
read the key from the DATABENTO_API_KEY environment variable and never print
or store it. Databento data is licensed: neither the saved files nor the
output may be published or committed.

Library use (the platform's entry point is `build_curve_request`):

    import databento_futures_curve as dfc
    build = dfc.build_curve_request(
        "CL", "2026-11-13",
        definitions=dfc.read_records("CL_2026-11-13_definition.jsonl"),
        statistics=dfc.read_records("CL_2026-11-13_statistics.jsonl"),
        interpolation="Linear")
    build.request   # the /build-commodity-curves request (dict)
    build.contract  # the contract alone (dict)
    build.report    # what was read, per month (dict; not part of a request)

Python 3.9+ standard library only (zoneinfo needs the system time zone data
or the `tzdata` package).
"""

from __future__ import annotations

import argparse
import calendar
import dataclasses
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Iterable, Optional

PRODUCTS_FILE = Path(__file__).resolve().parent / "products.json"

# Databento record facts (documentation, see README.md "Databento facts").
RTYPE_DEFINITION = 19
RTYPE_STATISTICS = 24
STAT_TYPE_SETTLEMENT = 3
UPDATE_ACTION_ADD = 1
UPDATE_ACTION_DELETE = 2
FLAG_FINAL = 1 << 0       # final, as opposed to preliminary
FLAG_ACTUAL = 1 << 1      # actual, as opposed to theoretical
FLAG_INTRADAY = 1 << 3    # intraday settlement, before the end-of-day one
INSTRUMENT_CLASS_FUTURE = "F"
FIXED_POINT_SCALE = 1_000_000_000
UNDEF_PRICE = 2**63 - 1
UNDEF_TIMESTAMP = 2**64 - 1

MONTH_CODES = "FGHJKMNQUVXZ"
INTERPOLATIONS = ("Linear", "LogLinear", "BackwardFlat", "ForwardFlat",
                  "KrugerCubic", "NaturalCubic")
API_KEY_ENV = "DATABENTO_API_KEY"
# Settlements are first published shortly after the settlement window and
# finalised later; a Friday session's statistics can appear on the
# following Sunday. The statistics query therefore covers the as-of date
# and the next STATISTICS_WINDOW_DAYS - 1 days; records are selected by
# their session date (ts_ref), not by when they were received.
STATISTICS_WINDOW_DAYS = 4


class CurveSourceError(ValueError):
    """A refusal of the tool. `reason` is a stable code a program can act on:
    NoApiKey, PackageMissing, KeyRejected, NotEntitled, OutsideAccountRange, VendorError,
    UnknownProduct, BadInput, BadRecords, NoData, MonthGap, AmbiguousMonth,
    NeedsInterpolation, NeedsExtrapolation."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclasses.dataclass
class CurveBuild:
    request: dict
    contract: dict
    report: dict


# ---------------------------------------------------------------------------
# product table
# ---------------------------------------------------------------------------

PRODUCT_COLUMNS = ("dataset", "parent_symbol", "contract_id", "pricing_calendar",
                   "listed_months", "price_multiplier", "expiration_timezone")


def load_products(path: Optional[Path] = None) -> dict:
    """{root: row} from the product table (default: products.json beside this file)."""
    with open(path or PRODUCTS_FILE) as f:
        table = json.load(f)["products"]
    for root, row in table.items():
        missing = [c for c in PRODUCT_COLUMNS if c not in row]
        if missing:
            raise CurveSourceError("BadInput", f"product table row {root}: missing {missing}")
        bad = [c for c in row["listed_months"] if c not in MONTH_CODES]
        if bad or not row["listed_months"]:
            raise CurveSourceError("BadInput",
                                   f"product table row {root}: listed_months {row['listed_months']!r}")
    return table


def product_row(product, products: Optional[dict] = None) -> tuple:
    """(root, row) for a root name or an explicit row dict {"root": ..., columns...}."""
    if isinstance(product, dict):
        row = dict(product)
        root = row.pop("root", None) or row.get("contract_id")
        missing = [c for c in PRODUCT_COLUMNS if c not in row]
        if missing:
            raise CurveSourceError("BadInput", f"product row: missing {missing}")
        return root, row
    table = products if products is not None else load_products()
    key = str(product).strip().upper()
    if key not in table:
        raise CurveSourceError(
            "UnknownProduct",
            f"unknown product {product!r}; known: {', '.join(sorted(table))} "
            f"(add a row to {PRODUCTS_FILE.name})")
    return key, table[key]


# ---------------------------------------------------------------------------
# reading saved records (JSON lines, standard library)
# ---------------------------------------------------------------------------

_ISO_TS = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?)?"
    r"\s*(Z|[+-]\d{2}:?\d{2})?$")


def parse_ts(value) -> Optional[int]:
    """Nanoseconds since the UNIX epoch (UTC) from a Databento timestamp:
    an integer or integer string (raw encoding) or an ISO 8601 string
    (pretty_ts). None for null / the undefined sentinel / 0."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"timestamp {value!r}")
    if isinstance(value, int):
        ns = value
    else:
        text = str(value).strip()
        if re.fullmatch(r"-?\d+", text):
            ns = int(text)
        else:
            m = _ISO_TS.match(text)
            if not m:
                raise ValueError(f"timestamp {value!r}")
            y, mo, d, hh, mi, ss, frac, tz = m.groups()
            secs = calendar.timegm((int(y), int(mo), int(d), int(hh or 0), int(mi or 0),
                                    int(ss or 0), 0, 0, 0))
            if tz and tz != "Z":
                sign = 1 if tz[0] == "+" else -1
                digits = tz[1:].replace(":", "")
                secs -= sign * (int(digits[:2]) * 3600 + int(digits[2:]) * 60)
            ns = secs * FIXED_POINT_SCALE + (int((frac or "0").ljust(9, "0")) if frac else 0)
    if ns == 0 or ns == UNDEF_TIMESTAMP:
        return None
    return ns


def parse_price(value) -> Optional[float]:
    """Price in conventional units: a decimal string or float (pretty_px) is
    taken as is; an integer or integer string (raw encoding) is fixed-point
    1e-9. None for null / the undefined sentinel."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"price {value!r}")
    if isinstance(value, int):
        raw = value
    elif isinstance(value, float):
        return value
    else:
        text = str(value).strip()
        if re.fullmatch(r"-?\d+", text):
            raw = int(text)
        else:
            return float(text)
    if raw == UNDEF_PRICE:
        return None
    return raw / FIXED_POINT_SCALE


def _field(rec: dict, name: str):
    """A record field, from the record or its `hd` header object."""
    if name in rec:
        return rec[name]
    hd = rec.get("hd")
    if isinstance(hd, dict):
        return hd.get(name)
    return None


def _int_field(rec, name):
    v = _field(rec, name)
    if v is None or v == "":
        return None
    return int(v)


def read_records(path) -> list:
    """Records of a saved Databento JSON-lines response (one object per line)."""
    records = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                raise CurveSourceError(
                    "BadRecords",
                    f"{path}: line {n} is not JSON ({e.msg}); save responses with "
                    f"encoding=json (JSON lines), not dbn or csv") from None
            if not isinstance(rec, dict):
                raise CurveSourceError("BadRecords", f"{path}: line {n} is not a JSON object")
            records.append(rec)
    return records


def _check_rtype(records, expected, what):
    for i, rec in enumerate(records):
        rtype = _int_field(rec, "rtype")
        if rtype is not None and rtype != expected:
            raise CurveSourceError(
                "BadRecords",
                f"{what} record {i} has rtype {rtype}, expected {expected} "
                f"(were the definition and statistics files swapped?)")


# ---------------------------------------------------------------------------
# mapping
# ---------------------------------------------------------------------------

def _iso_date(ns: int) -> dt.date:
    return dt.datetime.fromtimestamp(ns // FIXED_POINT_SCALE, dt.timezone.utc).date()


def expiration_to_last_trade_date(ns: int, timezone: str) -> dt.date:
    """Calendar date of `expiration` in the exchange time zone; an expiration
    at exactly 00:00:00 UTC is a date-only value and keeps its UTC date."""
    if ns % (86400 * FIXED_POINT_SCALE) == 0:
        return _iso_date(ns)
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(timezone)
    except Exception as e:  # missing tz database
        raise CurveSourceError(
            "BadInput", f"time zone {timezone!r} unavailable ({e}); install the tzdata package") from None
    utc = dt.datetime.fromtimestamp(ns // FIXED_POINT_SCALE, dt.timezone.utc)
    return utc.astimezone(tz).date()


def _parse_month(text, what) -> str:
    if text is None:
        return None
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", str(text)):
        raise CurveSourceError("BadInput", f"{what} {text!r} is not YYYY-MM")
    return str(text)


def _parse_date(text, what) -> dt.date:
    try:
        return dt.date.fromisoformat(str(text))
    except ValueError:
        raise CurveSourceError("BadInput", f"{what} {text!r} is not YYYY-MM-DD") from None


def _month_iter(first: str, last: str):
    y, m = int(first[:4]), int(first[5:])
    ly, lm = int(last[:4]), int(last[5:])
    while (y, m) <= (ly, lm):
        yield f"{y:04d}-{m:02d}", m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def futures_from_definitions(definitions: Iterable[dict], root: str, row: dict) -> tuple:
    """({instrument_id: future}, counts) for the outright futures among the
    definition records, the last definition of each instrument winning."""
    latest = {}
    counts = {"records": 0, "not_future": 0, "deleted": 0, "user_defined": 0}
    for rec in definitions:
        counts["records"] += 1
        iid = _int_field(rec, "instrument_id")
        if iid is None:
            raise CurveSourceError("BadRecords", "definition record without instrument_id")
        key = (parse_ts(_field(rec, "ts_recv")) or 0, _int_field(rec, "sequence") or 0, counts["records"])
        if iid not in latest or key >= latest[iid][0]:
            latest[iid] = (key, rec)
    futures = {}
    for iid, (_, rec) in latest.items():
        if str(_field(rec, "instrument_class") or "") != INSTRUMENT_CLASS_FUTURE:
            counts["not_future"] += 1
            continue
        if str(_field(rec, "security_update_action") or "") == "D":
            counts["deleted"] += 1
            continue
        if str(_field(rec, "user_defined_instrument") or "N") == "Y":
            counts["user_defined"] += 1
            continue
        raw_symbol = str(_field(rec, "raw_symbol") or "")
        year, month = _int_field(rec, "maturity_year"), _int_field(rec, "maturity_month")
        if not year or not month or year == 65535 or not 1 <= month <= 12:
            raise CurveSourceError(
                "BadRecords",
                f"future {raw_symbol or iid}: maturity_year/maturity_month missing ({year}, {month})")
        sym = re.fullmatch(re.escape(root) + r"([FGHJKMNQUVXZ])(\d{1,2})", raw_symbol)
        if sym and MONTH_CODES.index(sym.group(1)) + 1 != month:
            raise CurveSourceError(
                "BadRecords",
                f"future {raw_symbol}: month code {sym.group(1)} disagrees with maturity_month {month}")
        expiration = parse_ts(_field(rec, "expiration"))
        if expiration is None:
            raise CurveSourceError("BadRecords", f"future {raw_symbol or iid}: no expiration")
        futures[iid] = {
            "instrument_id": iid,
            "raw_symbol": raw_symbol,
            "month": f"{year:04d}-{month:02d}",
            "expiration": dt.datetime.fromtimestamp(expiration / FIXED_POINT_SCALE, dt.timezone.utc)
                            .strftime("%Y-%m-%dT%H:%M:%SZ"),
            "last_trade_date": expiration_to_last_trade_date(expiration, row["expiration_timezone"]),
        }
    return futures, counts


def settlements_from_statistics(statistics: Iterable[dict], as_of: dt.date,
                                instrument_ids) -> tuple:
    """({instrument_id: selection}, counts): per instrument, the last final
    and the last preliminary end-of-day settlement whose session date
    (`ts_ref`) is `as_of`; a later delete clears both."""
    rows = []
    counts = {"records": 0, "not_settlement": 0, "other_instrument": 0, "no_session_date": 0,
              "other_session_date": 0, "intraday": 0, "null_price": 0}
    for n, rec in enumerate(statistics):
        counts["records"] += 1
        if _int_field(rec, "stat_type") != STAT_TYPE_SETTLEMENT:
            counts["not_settlement"] += 1
            continue
        iid = _int_field(rec, "instrument_id")
        if iid not in instrument_ids:
            counts["other_instrument"] += 1
            continue
        ts_ref = parse_ts(_field(rec, "ts_ref"))
        if ts_ref is None:
            counts["no_session_date"] += 1
            continue
        if _iso_date(ts_ref) != as_of:
            counts["other_session_date"] += 1
            continue
        flags = _int_field(rec, "stat_flags")
        if flags is not None and flags & FLAG_INTRADAY:
            counts["intraday"] += 1
            continue
        action = _int_field(rec, "update_action")
        order = (parse_ts(_field(rec, "ts_recv")) or 0, _int_field(rec, "sequence") or 0, n)
        rows.append((order, iid, action, flags, _field(rec, "price")))
    rows.sort(key=lambda r: r[0])
    out = {}
    for _, iid, action, flags, price_field in rows:
        sel = out.setdefault(iid, {"final": None, "preliminary": None, "records": 0, "deleted": False})
        sel["records"] += 1
        if action == UPDATE_ACTION_DELETE:
            sel["final"] = sel["preliminary"] = None
            sel["deleted"] = True
            continue
        price = parse_price(price_field)
        if price is None:
            counts["null_price"] += 1
            continue
        entry = {"price": price, "flags": flags}
        sel["deleted"] = False
        if flags is not None and flags & FLAG_FINAL:
            sel["final"] = entry
        else:
            sel["preliminary"] = entry
    return out, counts


def build_curve_request(product, as_of, definitions: Iterable[dict], statistics: Iterable[dict], *,
                        from_month: Optional[str] = None, to_month: Optional[str] = None,
                        interpolation: Optional[str] = None, extrapolate_flat: bool = False,
                        pricing_holidays: Iterable[str] = (), contract_id: Optional[str] = None,
                        accept_preliminary: bool = False,
                        require_buildable: bool = True,
                        query_windows_used: Optional[dict] = None,
                        products: Optional[dict] = None) -> CurveBuild:
    """Map one product's Databento definition and statistics records for one
    session date to a `/build-commodity-curves` request.

    `product` is a root of the product table (or a row dict); `as_of` the
    session date (YYYY-MM-DD, also the request's `as_of_date`); `definitions`
    and `statistics` the decoded records (dicts, as `read_records` returns).
    Months: every outright future whose last trading date is on or after
    `as_of`, optionally narrowed to `from_month`..`to_month` (YYYY-MM,
    both included), in month order. A month's `price` is its final
    end-of-day settlement for the session `as_of` (the latest one received);
    without one the month has no price (a preliminary one is used only with
    `accept_preliminary`). `pricing_holidays` (dates) are written as given,
    sorted; none are invented. With `require_buildable` (default) a request
    the engine would refuse for want of `interpolation` / `extrapolate_flat`
    is refused here first. `query_windows_used` (what download_records
    returns / read_window reads) goes into the report; a statistics window
    shortened to the account's range adds a warning and is named when no
    settlement is found. Raises CurveSourceError."""
    root, row = product_row(product, products)
    as_of_date = _parse_date(as_of, "as-of date")
    from_month = _parse_month(from_month, "from month")
    to_month = _parse_month(to_month, "to month")
    if from_month and to_month and from_month > to_month:
        raise CurveSourceError("BadInput", f"from month {from_month} is after to month {to_month}")
    if interpolation is not None and interpolation not in INTERPOLATIONS:
        raise CurveSourceError("BadInput",
                               f"interpolation {interpolation!r}; one of {', '.join(INTERPOLATIONS)}")
    holidays = sorted({_parse_date(h, "pricing holiday").isoformat() for h in pricing_holidays})

    definitions = list(definitions)
    statistics = list(statistics)
    _check_rtype(definitions, RTYPE_DEFINITION, "definition")
    _check_rtype(statistics, RTYPE_STATISTICS, "statistics")

    futures, def_counts = futures_from_definitions(definitions, root, row)
    if not futures:
        raise CurveSourceError(
            "NoData",
            f"no {root} futures definitions in the {len(definitions)} definition records "
            f"for {as_of_date} ({as_of_date.strftime('%A')}): a date before the data start or "
            f"the product's listing, or the wrong file")

    by_month = {}
    expired = 0
    for fut in futures.values():
        if fut["last_trade_date"] < as_of_date:
            expired += 1
            continue
        if from_month and fut["month"] < from_month or to_month and fut["month"] > to_month:
            continue
        by_month.setdefault(fut["month"], []).append(fut)
    for month, futs in by_month.items():
        if len(futs) > 1:
            raise CurveSourceError(
                "AmbiguousMonth",
                f"{month}: several outright futures ({', '.join(f['raw_symbol'] for f in futs)})")
    if not by_month:
        raise CurveSourceError(
            "NoData", f"no live {root} futures month for {as_of_date}"
            + (f" in {from_month or '...'}..{to_month or '...'}" if from_month or to_month else ""))
    months = sorted(by_month)
    present = set(months)
    gaps = [m for m, mm in _month_iter(months[0], months[-1])
            if MONTH_CODES[mm - 1] in row["listed_months"] and m not in present]
    if gaps:
        raise CurveSourceError(
            "MonthGap",
            f"listed months without a futures definition: {', '.join(gaps)} (between {months[0]} "
            f"and {months[-1]}); a month left out shifts the nearby months of a swap, so the tool "
            f"does not skip it: narrow the month range or check the definition file")
    chosen = [by_month[m][0] for m in months]
    for a, b in zip(chosen, chosen[1:]):
        if b["last_trade_date"] <= a["last_trade_date"]:
            raise CurveSourceError(
                "BadRecords", f"last trading dates not ascending: {a['month']} {a['last_trade_date']}, "
                              f"{b['month']} {b['last_trade_date']}")

    settlements, stat_counts = settlements_from_statistics(
        statistics, as_of_date, {f["instrument_id"] for f in chosen})
    stat_window = (query_windows_used or {}).get("statistics") or {}
    if stat_window:
        stat_counts.update({k: stat_window[k] for k in
                            ("window_end_requested", "window_end_used", "reason") if k in stat_window})
    warnings = _shortened_window_warnings(as_of_date.isoformat(), stat_window)
    multiplier = float(row["price_multiplier"])
    out_months, report_months = [], []
    priced = 0
    for fut in chosen:
        sel = settlements.get(fut["instrument_id"])
        entry, status = None, "NoSettlement"
        if sel is not None:
            if sel["final"] is not None:
                entry, status = sel["final"], "Final"
            elif sel["preliminary"] is not None:
                if accept_preliminary:
                    entry, status = sel["preliminary"], "Preliminary"
                else:
                    status = "PreliminaryOnly"
            elif sel["deleted"]:
                status = "Deleted"
        month = {"month": fut["month"], "last_trade_date": fut["last_trade_date"].isoformat()}
        rep = {"month": fut["month"], "raw_symbol": fut["raw_symbol"],
               "instrument_id": fut["instrument_id"], "expiration": fut["expiration"],
               "last_trade_date": month["last_trade_date"], "status": status,
               "settlement_records": sel["records"] if sel else 0}
        if entry is not None:
            month["price"] = entry["price"] * multiplier
            rep["price"] = month["price"]
            rep["stat_flags"] = entry["flags"]
            rep["actual"] = None if entry["flags"] is None else bool(entry["flags"] & FLAG_ACTUAL)
            priced += 1
        out_months.append(month)
        report_months.append(rep)

    if priced == 0:
        hint = ""
        if stat_counts["no_session_date"]:
            hint = f"; {stat_counts['no_session_date']} settlement records had no session date (ts_ref)"
        prelim = sum(1 for r in report_months if r["status"] == "PreliminaryOnly")
        if prelim:
            hint += f"; {prelim} months have only a preliminary settlement (--accept-preliminary)"
        if stat_window.get("reason") == "AccountRange":
            hint += (f"; the account's readable range ended at {stat_window['window_end_used']} and "
                     f"the final settlement may be published after it")
        raise CurveSourceError(
            "NoData",
            f"no {root} settlement for the session {as_of_date} ({as_of_date.strftime('%A')}): "
            f"an exchange holiday or weekend, a date before the data start, or settlements not "
            f"yet published{hint}")

    contract = {"id": contract_id or row["contract_id"],
                "pricing_calendar": row["pricing_calendar"]}
    if holidays:
        contract["pricing_holidays"] = holidays
    contract["months"] = out_months

    curve = {"contract": contract}
    unpriced = [m["month"] for m in out_months if "price" not in m]
    if unpriced and require_buildable:
        if interpolation is None:
            raise CurveSourceError(
                "NeedsInterpolation",
                f"live months without a settlement ({', '.join(unpriced)}): give an interpolation "
                f"({', '.join(INTERPOLATIONS)}) or narrow the month range")
        first = next(i for i, m in enumerate(out_months) if "price" in m)
        last = max(i for i, m in enumerate(out_months) if "price" in m)
        outside = [m["month"] for i, m in enumerate(out_months)
                   if "price" not in m and (i < first or i > last)]
        if outside and not extrapolate_flat:
            raise CurveSourceError(
                "NeedsExtrapolation",
                f"months without a settlement outside the settled ones ({', '.join(outside)}): "
                f"pass extrapolate_flat (nearest settlement) or narrow the month range")
    if interpolation is not None:
        curve["interpolation"] = interpolation
    curve["extrapolate_flat"] = bool(extrapolate_flat)
    request = {"pricing": {"as_of_date": as_of_date.isoformat()}, "curves": [curve]}

    report = {
        "product": root,
        "as_of_date": as_of_date.isoformat(),
        "dataset": row["dataset"],
        "parent_symbol": row["parent_symbol"],
        "months_written": len(out_months),
        "months_priced": priced,
        "months_without_price": unpriced,
        "expired_futures_dropped": expired,
        "definitions": def_counts,
        "statistics": stat_counts,
        "warnings": warnings,
        "months": report_months,
    }
    return CurveBuild(request=request, contract=contract, report=report)


# ---------------------------------------------------------------------------
# live paths (need the `databento` package and DATABENTO_API_KEY)
# ---------------------------------------------------------------------------

def query_windows(as_of) -> dict:
    """{schema: (start, end)} of the two queries for a session date (UTC
    dates, end exclusive)."""
    d = _parse_date(as_of, "as-of date")
    return {"definition": (d.isoformat(), (d + dt.timedelta(days=1)).isoformat()),
            "statistics": (d.isoformat(), (d + dt.timedelta(days=STATISTICS_WINDOW_DAYS)).isoformat())}


def saved_file_names(root: str, as_of) -> dict:
    d = _parse_date(as_of, "as-of date").isoformat()
    return {"definition": f"{root}_{d}_definition.jsonl",
            "statistics": f"{root}_{d}_statistics.jsonl"}


def _api_key() -> str:
    key = os.environ.get(API_KEY_ENV, "").strip()
    if not key:
        raise CurveSourceError("NoApiKey", f"no Databento key: set the {API_KEY_ENV} environment variable")
    return key


def _client():
    key = _api_key()
    try:
        import databento  # noqa: PLC0415 (lazy: only the live paths need it)
    except ImportError:
        raise CurveSourceError(
            "PackageMissing",
            "the live paths need the databento package (pip install databento); "
            "offline mode does not") from None
    return databento.Historical(key), key


def _vendor_error(exc, key, dataset) -> CurveSourceError:
    status = getattr(exc, "http_status", None)
    text = str(exc).replace(key, "<key>") if key else str(exc)
    if status == 401:
        return CurveSourceError("KeyRejected", f"Databento rejected the key (401): {text}")
    if status == 403:
        return CurveSourceError("NotEntitled",
                                f"no entitlement for dataset {dataset} on this account (403): {text}")
    return CurveSourceError("VendorError", f"Databento error ({status or type(exc).__name__}): {text}")


def _end_clamped(end: str) -> str:
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    return min(end, today)


def _check_window(as_of, windows):
    for schema, (start, end) in windows.items():
        if end <= start:
            raise CurveSourceError(
                "NoData", f"{as_of} is today (UTC) or later: no complete {schema} data yet")


# A refusal for a range the account may not read (documented case name of
# the 422 seen on a pay-as-you-go account; the message says "Try again with
# an end time before <timestamp>").
UNAVAILABLE_RANGE_CASE = "dataset_unavailable_range"
_LIMIT_IN_TEXT = re.compile(
    r"end time before\s+(\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]+)?(?:Z|[+-]\d{2}:?\d{2})?)")
# Warn when a shortened statistics window ends less than this after the end
# of the session date (UTC): the final settlement may come later.
FINAL_SETTLEMENT_MARGIN_HOURS = 6


def _error_detail(exc) -> dict:
    body = getattr(exc, "json_body", None)
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if isinstance(detail, dict) else {}


def _is_unavailable_range(exc) -> bool:
    if getattr(exc, "http_status", None) != 422:
        return False
    return _error_detail(exc).get("case") == UNAVAILABLE_RANGE_CASE or UNAVAILABLE_RANGE_CASE in str(exc)


def _limit_from_refusal(exc) -> Optional[str]:
    """The newest readable time named by an unavailable-range refusal: a
    structured field of the error's detail if there is one, else the
    timestamp in its message ("... end time before <timestamp>")."""
    detail = _error_detail(exc)
    for name in ("available_end", "end", "limit"):
        value = detail.get(name)
        if isinstance(value, str):
            try:
                if parse_ts(value) is not None:
                    return value
            except ValueError:
                pass
    for text in (detail.get("message"), str(exc)):
        m = _LIMIT_IN_TEXT.search(text or "")
        if m:
            value = m.group(1).rstrip(".")
            try:
                if parse_ts(value) is not None:
                    return value
            except ValueError:
                pass
    return None


def _limit_from_dataset_range(client, dataset, schema, requested_end) -> Optional[str]:
    """`metadata.get_dataset_range` (documented as the available range given
    the user's entitlements): the schema's end, else the dataset's, when it
    is before the requested end. None when unavailable."""
    try:
        rng = client.metadata.get_dataset_range(dataset=dataset)
    except Exception:
        return None
    end = None
    if isinstance(rng, dict):
        per_schema = rng.get("schema")
        if isinstance(per_schema, dict) and isinstance(per_schema.get(schema), dict):
            end = per_schema[schema].get("end")
        end = end or rng.get("end")
    try:
        if isinstance(end, str) and parse_ts(end) is not None and \
                parse_ts(end) < parse_ts(requested_end):
            return end
    except ValueError:
        pass
    return None


def _outside_range(dataset, limit, start) -> CurveSourceError:
    newest = f"the newest readable time for this key is {limit}" if limit else \
        "the newest readable time for this key could not be read from Databento's answer"
    return CurveSourceError(
        "OutsideAccountRange",
        f"Databento refused the range of dataset {dataset} from {start}: data newer than about "
        f"24 hours needs a Databento subscription or licence for this dataset; {newest}; try an "
        f"earlier date")


def _call_in_account_range(call, client, key, dataset, schema, start, end):
    """call(end) for the full window; on an unavailable-range refusal, once
    more with the end clamped to the account's limit (never a loop).
    Returns (result, window) with window = {window_end_requested,
    window_end_used[, reason]}."""
    window = {"window_start": start, "window_end_requested": end, "window_end_used": end}
    try:
        return call(end), window
    except CurveSourceError:
        raise
    except Exception as e:
        if not _is_unavailable_range(e):
            raise _vendor_error(e, key, dataset) from None
        limit = _limit_from_refusal(e) or _limit_from_dataset_range(client, dataset, schema, end)
    if limit is None or parse_ts(limit) <= parse_ts(start):
        raise _outside_range(dataset, limit, start)
    window.update(window_end_used=limit, reason="AccountRange")
    try:
        return call(limit), window
    except Exception as e:
        raise _vendor_error(e, key, dataset) from None


def _shortened_window_warnings(as_of, window) -> list:
    if window.get("reason") != "AccountRange":
        return []
    d = _parse_date(as_of, "as-of date")
    session_end = calendar.timegm((d + dt.timedelta(days=1)).timetuple()) * FIXED_POINT_SCALE
    if parse_ts(window["window_end_used"]) < session_end + FINAL_SETTLEMENT_MARGIN_HOURS * 3600 * FIXED_POINT_SCALE:
        return [f"the statistics window was shortened to the account's readable range, ending "
                f"{window['window_end_used']}, less than {FINAL_SETTLEMENT_MARGIN_HOURS} hours after the "
                f"end of the session date {d}: the final settlement may be published after it"]
    return []


def estimate_cost(product, as_of, products: Optional[dict] = None, *, client=None) -> dict:
    """{"definition": USD, "statistics": USD, "total": USD, "windows": {schema:
    window}} from Databento's cost estimate of the two queries; a window the
    account may not read in full is shortened as in download_records."""
    root, row = product_row(product, products)
    client, key = (client, None) if client is not None else _client()
    windows = {s: (a, _end_clamped(b)) for s, (a, b) in query_windows(as_of).items()}
    _check_window(as_of, windows)
    out, used = {}, {}
    for schema, (start, end) in windows.items():
        def call(e, schema=schema, start=start):
            return float(client.metadata.get_cost(
                dataset=row["dataset"], symbols=[row["parent_symbol"]], stype_in="parent",
                schema=schema, start=start, end=e))
        out[schema], used[schema] = _call_in_account_range(
            call, client, key, row["dataset"], schema, start, end)
    out["total"] = out["definition"] + out["statistics"]
    out["windows"] = used
    return out


def window_file_name(root: str, as_of) -> str:
    return f"{root}_{_parse_date(as_of, 'as-of date').isoformat()}_window.json"


def read_window(directory, root: str, as_of) -> Optional[dict]:
    """The query windows saved by download_records next to the records (None if absent)."""
    path = Path(directory) / window_file_name(root, as_of)
    return json.loads(path.read_text()) if path.is_file() else None


def download_records(product, as_of, out_dir, products: Optional[dict] = None, *, client=None) -> dict:
    """Query the two responses and save them as JSON lines in `out_dir` (the
    offline format), with the windows used in <ROOT>_<DATE>_window.json.
    The full windows are asked for first; if Databento refuses a range the
    account may not read, the end is clamped once to the limit it names.
    Returns {"definition": path, "statistics": path, "windows": {schema: window}}."""
    root, row = product_row(product, products)
    client, key = (client, None) if client is not None else _client()
    windows = {s: (a, _end_clamped(b)) for s, (a, b) in query_windows(as_of).items()}
    _check_window(as_of, windows)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = saved_file_names(root, as_of)
    out, used = {}, {}
    for schema, (start, end) in windows.items():
        path = out_dir / names[schema]

        def call(e, schema=schema, start=start, path=path):
            store = client.timeseries.get_range(
                dataset=row["dataset"], symbols=[row["parent_symbol"]], stype_in="parent",
                schema=schema, start=start, end=e)
            store.to_json(path, pretty_px=True, pretty_ts=True, map_symbols=True)
            return path
        out[schema], used[schema] = _call_in_account_range(
            call, client, key, row["dataset"], schema, start, end)
    (out_dir / window_file_name(root, as_of)).write_text(json.dumps(used, indent=2) + "\n")
    out["windows"] = used
    return out


def window_note(windows: Optional[dict]) -> list:
    """One line per shortened window (for the command line)."""
    lines = []
    for schema, w in (windows or {}).items():
        if w.get("reason") == "AccountRange":
            lines.append(f"{schema} window shortened to the account's readable range: end "
                         f"{w['window_end_used']} instead of {w['window_end_requested']}")
    return lines


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------

def _holidays_arg(text):
    if not text:
        return []
    if text.startswith("@"):
        body = Path(text[1:]).read_text()
        try:
            values = json.loads(body)
        except json.JSONDecodeError:
            values = body.split()
        return [str(v) for v in values]
    return [t for t in re.split(r"[,\s]+", text) if t]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Build a /build-commodity-curves request from Databento futures settlements.")
    p.add_argument("product", help="product root of products.json (CL, NG)")
    p.add_argument("--date", required=True, help="session / as-of date YYYY-MM-DD")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--offline", metavar="DIR",
                     help="read <ROOT>_<DATE>_definition.jsonl and _statistics.jsonl from DIR")
    src.add_argument("--download", metavar="DIR",
                     help="query Databento (DATABENTO_API_KEY), save the two files in DIR, then build")
    src.add_argument("--estimate-cost", action="store_true",
                     help="print Databento's cost estimate of the two queries and stop")
    p.add_argument("--from-month", help="first delivery month YYYY-MM (included)")
    p.add_argument("--to-month", help="last delivery month YYYY-MM (included)")
    p.add_argument("--interpolation", choices=INTERPOLATIONS,
                   help="how the engine fills live months without a settlement")
    p.add_argument("--extrapolate-flat", action="store_true",
                   help="months without a settlement before the first / after the last settled one "
                        "take the nearest settlement")
    p.add_argument("--pricing-holidays", default="",
                   help="dates that are not pricing days of the contract: comma-separated, or "
                        "@FILE (JSON list or one date per line); none by default")
    p.add_argument("--id", dest="contract_id", help="contract id in the request (default: product table)")
    p.add_argument("--accept-preliminary", action="store_true",
                   help="use a preliminary settlement when a month has no final one")
    p.add_argument("--output", choices=("request", "contract"), default="request")
    p.add_argument("--out", help="write the JSON here (default: stdout)")
    p.add_argument("--report", help="write the per-month report (JSON) here")
    p.add_argument("--products", help="product table (default: products.json beside the tool)")
    args = p.parse_args(argv)

    try:
        products = load_products(Path(args.products) if args.products else None)
        root, row = product_row(args.product, products)
        if args.estimate_cost:
            cost = estimate_cost(root, args.date, products)
            w = cost["windows"]
            for schema in ("definition", "statistics"):
                print(f"{root} {schema} {row['parent_symbol']} {row['dataset']} "
                      f"{w[schema]['window_start']}..{w[schema]['window_end_used']}: "
                      f"USD {cost[schema]:.6f}")
            for line in window_note(w):
                print(line)
            print(f"total: USD {cost['total']:.6f}")
            return 0
        if args.download:
            saved = download_records(root, args.date, args.download, products)
            for schema in ("definition", "statistics"):
                print(f"saved {schema}: {saved[schema]}", file=sys.stderr)
            for line in window_note(saved["windows"]):
                print(line, file=sys.stderr)
            base = Path(args.download)
        else:
            base = Path(args.offline)
        names = saved_file_names(root, args.date)
        files = {s: base / n for s, n in names.items()}
        for s, f in files.items():
            if not f.is_file():
                raise CurveSourceError("BadInput", f"{s} file not found: {f}")
        build = build_curve_request(
            root, args.date,
            definitions=read_records(files["definition"]),
            statistics=read_records(files["statistics"]),
            from_month=args.from_month, to_month=args.to_month,
            interpolation=args.interpolation, extrapolate_flat=args.extrapolate_flat,
            pricing_holidays=_holidays_arg(args.pricing_holidays),
            contract_id=args.contract_id, accept_preliminary=args.accept_preliminary,
            require_buildable=args.output == "request",
            query_windows_used=read_window(base, root, args.date), products=products)
    except CurveSourceError as e:
        print(f"error [{e.reason}]: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"error [BadInput]: {e}", file=sys.stderr)
        return 2

    payload = build.request if args.output == "request" else build.contract
    text = json.dumps(payload, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text)
    else:
        sys.stdout.write(text)
    if args.report:
        Path(args.report).write_text(json.dumps(build.report, indent=2) + "\n")
    r = build.report
    for w in r["warnings"]:
        print(f"warning: {w}", file=sys.stderr)
    print(f"{r['product']} {r['as_of_date']}: {r['months_written']} months, {r['months_priced']} "
          f"settled, without price: {', '.join(r['months_without_price']) or 'none'}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
