"""SYNTHETIC Databento-shaped records for the commodity quote tool tests.

Written by hand in the shape of Databento's JSON-lines encoding of the
`definition` and `statistics` schemas (record header under `hd`, 64-bit
integers as strings, `pretty_px` / `pretty_ts` strings, or the raw
fixed-point / nanosecond integers). Instrument ids (99xxxxxxx), last trading
times and prices are made up and round; no vendor record is used.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL_DIR = REPO / "tools" / "market_data"
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import databento_futures_curve as dfc  # noqa: E402

AS_OF = "2026-11-13"          # a Friday
PREVIOUS = "2026-11-12"       # the session before
NS = 1_000_000_000

# (month code + year digit, maturity year, month, expiration as pretty_ts)
MONTHS = [
    ("X6", 2026, 11, "2026-10-20T19:30:00.000000000Z"),   # expired before AS_OF
    ("Z6", 2026, 12, "2026-11-20T19:30:00.000000000Z"),
    ("F7", 2027, 1, "2026-12-21T19:30:00.000000000Z"),
    ("G7", 2027, 2, "2027-01-20T19:30:00.000000000Z"),
    ("H7", 2027, 3, "2027-02-22T19:30:00.000000000Z"),
    ("J7", 2027, 4, "2027-03-22T19:30:00.000000000Z"),
    ("K7", 2027, 5, "2027-04-20T19:30:00.000000000Z"),
]
ROOT_BASE = {"CL": 990000001, "NG": 991000001}
SPREAD_ID = {"CL": 990000900, "NG": 991000900}

# synthetic settlements per root and session (G7 and J7 have none on AS_OF)
SETTLE = {
    ("CL", AS_OF): {"Z6": 50.0, "F7": 50.5, "H7": 51.5, "K7": 52.25},
    ("NG", AS_OF): {"Z6": 3.0, "F7": 3.25, "H7": 3.5, "K7": 3.75},
    ("CL", PREVIOUS): {"Z6": 49.0, "F7": 49.5, "G7": 49.75, "H7": 50.0, "J7": 50.25, "K7": 50.5},
}


def iid(root, code):
    return ROOT_BASE[root] + [m[0] for m in MONTHS].index(code)


def definition(sym, year, month, expiration, *, instrument_id, cls="F", asset="CL",
               ts_recv="2026-11-13T00:00:00.000000000Z", action="A", raw=False):
    exp = expiration
    if raw:
        exp = str(dfc.parse_ts(expiration))
        ts_recv = str(dfc.parse_ts(ts_recv))
    return {"ts_recv": ts_recv,
            "hd": {"ts_event": ts_recv, "rtype": 19, "publisher_id": 1, "instrument_id": instrument_id},
            "raw_symbol": sym, "instrument_class": cls, "security_type": "FUT", "asset": asset,
            "expiration": exp, "maturity_year": year, "maturity_month": month,
            "maturity_day": 0, "maturity_week": 0, "user_defined_instrument": "N",
            "security_update_action": action, "leg_count": 0, "symbol": sym}


def stat(instrument_id, price, *, stat_type=3, flags=3, ts_ref=AS_OF + "T00:00:00.000000000Z",
         ts_recv="2026-11-13T19:45:00.000000000Z", action=1, raw=False, sequence=1):
    p, r, t = price, ts_ref, ts_recv
    if raw:
        p = "9223372036854775807" if price is None else str(round(price * NS))
        r = str(dfc.parse_ts(ts_ref)) if ts_ref else "18446744073709551615"
        t = str(dfc.parse_ts(ts_recv))
    else:
        p = None if price is None else f"{price:.9f}"
    return {"ts_recv": t,
            "hd": {"ts_event": t, "rtype": 24, "publisher_id": 1, "instrument_id": instrument_id},
            "ts_ref": r, "price": p, "quantity": "9223372036854775807", "sequence": sequence,
            "ts_in_delta": 0, "stat_type": stat_type, "channel_id": 0, "update_action": action,
            "stat_flags": flags}


def definitions(root="CL", raw=False):
    recs = [definition(root + code, y, m, e, instrument_id=iid(root, code), asset=root, raw=raw)
            for code, y, m, e in MONTHS]
    recs.append(definition(f"{root}Z6-{root}F7", 2026, 12, "2026-11-20T19:30:00.000000000Z",
                           instrument_id=SPREAD_ID[root], cls="S", asset=root, raw=raw))
    return recs


def statistics(root="CL", date=AS_OF, raw=False):
    ref = date + "T00:00:00.000000000Z"
    recv = date + "T19:45:00.000000000Z"
    recs = [stat(iid(root, c), p, ts_ref=ref, ts_recv=recv, raw=raw)
            for c, p in SETTLE[(root, date)].items()]
    recs += [
        stat(SPREAD_ID[root], -0.5, ts_ref=ref, ts_recv=recv, raw=raw),            # spread
        stat(iid(root, "Z6"), 10_000.0, stat_type=9, ts_ref=ref, ts_recv=recv, raw=raw),  # OI
    ]
    if (root, date) == ("CL", AS_OF):
        recs.append(stat(iid("CL", "G7"), 49.0, ts_ref="2026-11-12T00:00:00.000000000Z",
                         ts_recv="2026-11-12T19:45:00.000000000Z", raw=raw))  # previous session
    return recs


def settled(root, date=AS_OF):
    """{YYYY-MM: synthetic settlement} for the live months of `root` on `date`."""
    month_of = {code: f"{y:04d}-{m:02d}" for code, y, m, _ in MONTHS}
    return {month_of[c]: p for c, p in SETTLE[(root, date)].items()}
