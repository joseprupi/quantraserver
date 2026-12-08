"""Tests for tools/market_data/databento_futures_curve.py.

Every record here is SYNTHETIC: written by hand in the shape of Databento's
JSON-lines encoding of the `definition` and `statistics` schemas (record
header under `hd`, 64-bit integers as strings, `pretty_px` / `pretty_ts`
strings or the raw fixed-point / nanosecond integers). Instrument ids
(99000000x), last trading times and prices are made up and round; no vendor
record is used.

  * mapping (pure Python, no server): months from the outright futures,
    last trading date from `expiration`, the final end-of-day settlement of
    the session `ts_ref` = as-of date, everything else ignored and counted;
    months without a settlement listed without a price; the refusals;
  * the command line in offline mode, the live paths without a key or
    without the package (no network call is ever made), the key never
    printed;
  * against the running engine: the request built from the synthetic
    records is accepted by /build-commodity-curves and every settled month
    comes back `Quoted` at its synthetic settlement.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import databento_synthetic as syn
from databento_synthetic import AS_OF, REPO, TOOL_DIR, stat, statistics

import databento_futures_curve as dfc  # noqa: E402

IDS = {"CL" + code: syn.iid("CL", code) for code, *_ in syn.MONTHS}
SETTLE = {"CL" + code: p for code, p in syn.SETTLE[("CL", AS_OF)].items()}


def definition(sym, year, month, expiration, *, iid=None, **kw):
    return syn.definition(sym, year, month, expiration,
                          instrument_id=iid if iid is not None else IDS[sym], **kw)


def definitions(raw=False):
    return syn.definitions("CL", raw=raw)


def build(**kw):
    kw.setdefault("interpolation", "Linear")
    return dfc.build_curve_request("CL", AS_OF, definitions(), statistics(), **kw)


# ---------------------------------------------------------------------------
# mapping
# ---------------------------------------------------------------------------

def test_module_does_not_import_databento():
    assert "databento" not in sys.modules


def test_product_table_rows():
    table = dfc.load_products()
    assert set(table) >= {"CL", "NG"}
    for root in ("CL", "NG"):
        row = table[root]
        assert set(row) == set(dfc.PRODUCT_COLUMNS)
        assert row["dataset"] == "GLBX.MDP3"
        assert row["parent_symbol"] == f"{root}.FUT"
        assert row["listed_months"] == "FGHJKMNQUVXZ"


def test_calendar_names_exist_in_the_engine_enum():
    enums = (REPO / "flatbuffers" / "fbs" / "enums.fbs").read_text()
    body = enums.split("enum Calendar", 1)[1].split("}", 1)[0]
    for row in dfc.load_products().values():
        assert f" {row['pricing_calendar']} =" in body


def test_request_shape_and_prices():
    b = build(pricing_holidays=["2026-12-25", "2026-11-26"])
    assert b.request == {
        "pricing": {"as_of_date": AS_OF},
        "curves": [{
            "contract": {
                "id": "CL", "pricing_calendar": "UnitedStatesNYSE",
                "pricing_holidays": ["2026-11-26", "2026-12-25"],
                "months": [
                    {"month": "2026-12", "last_trade_date": "2026-11-20", "price": 50.0},
                    {"month": "2027-01", "last_trade_date": "2026-12-21", "price": 50.5},
                    {"month": "2027-02", "last_trade_date": "2027-01-20"},
                    {"month": "2027-03", "last_trade_date": "2027-02-22", "price": 51.5},
                    {"month": "2027-04", "last_trade_date": "2027-03-22"},
                    {"month": "2027-05", "last_trade_date": "2027-04-20", "price": 52.25},
                ]},
            "interpolation": "Linear", "extrapolate_flat": False}]}
    assert b.contract is b.request["curves"][0]["contract"]
    r = b.report
    assert r["months_without_price"] == ["2027-02", "2027-04"]
    assert r["expired_futures_dropped"] == 1
    assert r["definitions"]["not_future"] == 1
    assert r["statistics"]["other_instrument"] == 1
    assert r["statistics"]["not_settlement"] == 1
    assert r["statistics"]["other_session_date"] == 1
    assert [m["status"] for m in r["months"]] == ["Final", "Final", "NoSettlement", "Final",
                                                 "NoSettlement", "Final"]


def test_raw_encoding_gives_the_same_request():
    pretty = build().request
    raw = dfc.build_curve_request("CL", AS_OF, definitions(raw=True), statistics(raw=True),
                                  interpolation="Linear").request
    assert raw == pretty


def test_flat_records_without_header_object():
    flat_defs = [{**{k: v for k, v in d.items() if k != "hd"}, **d["hd"]} for d in definitions()]
    flat_stats = [{**{k: v for k, v in s.items() if k != "hd"}, **s["hd"]} for s in statistics()]
    assert dfc.build_curve_request("CL", AS_OF, flat_defs, flat_stats,
                                   interpolation="Linear").request == build().request


def test_without_interpolation_everything_settled_is_fine():
    b = dfc.build_curve_request("CL", AS_OF, definitions(), statistics(),
                                from_month="2026-12", to_month="2027-01")
    assert [m["price"] for m in b.contract["months"]] == [50.0, 50.5]
    assert "interpolation" not in b.request["curves"][0]


def test_gaps_need_an_interpolation():
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, definitions(), statistics())
    assert e.value.reason == "NeedsInterpolation" and "2027-02, 2027-04" in str(e.value)
    # the contract alone can still be written
    b = dfc.build_curve_request("CL", AS_OF, definitions(), statistics(), require_buildable=False)
    assert "price" not in b.contract["months"][2]


def test_unsettled_month_after_the_last_settlement_needs_extrapolation():
    stats = [s for s in statistics() if s["hd"]["instrument_id"] != IDS["CLK7"]]
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, definitions(), stats, interpolation="Linear")
    assert e.value.reason == "NeedsExtrapolation" and "2027-04, 2027-05" in str(e.value)
    b = dfc.build_curve_request("CL", AS_OF, definitions(), stats, interpolation="Linear",
                                extrapolate_flat=True)
    assert b.request["curves"][0]["extrapolate_flat"] is True
    assert "price" not in b.contract["months"][-1]


def test_final_wins_preliminary_only_on_request():
    stats = statistics() + [
        # a later preliminary does not replace the final
        stat(IDS["CLZ6"], 60.0, flags=2, ts_recv="2026-11-13T20:00:00.000000000Z"),
        # CLG7: preliminary only
        stat(IDS["CLG7"], 50.75, flags=2),
        # CLF7: a later final replaces the earlier final
        stat(IDS["CLF7"], 50.55, flags=3, ts_recv="2026-11-14T02:00:00.000000000Z"),
    ]
    b = dfc.build_curve_request("CL", AS_OF, definitions(), stats, interpolation="Linear")
    prices = {m["month"]: m.get("price") for m in b.contract["months"]}
    assert prices["2026-12"] == 50.0 and prices["2027-01"] == 50.55 and prices["2027-02"] is None
    assert b.report["months"][2]["status"] == "PreliminaryOnly"
    b = dfc.build_curve_request("CL", AS_OF, definitions(), stats, interpolation="Linear",
                                accept_preliminary=True)
    assert {m["month"]: m.get("price") for m in b.contract["months"]}["2027-02"] == 50.75
    assert b.report["months"][2]["status"] == "Preliminary"


def test_intraday_and_deleted_settlements_are_not_used():
    stats = statistics() + [
        stat(IDS["CLG7"], 50.8, flags=1 | 2 | 8),                                  # intraday
        stat(IDS["CLH7"], 0.0, action=2, ts_recv="2026-11-13T21:00:00.000000000Z"),  # delete
    ]
    b = dfc.build_curve_request("CL", AS_OF, definitions(), stats, interpolation="Linear")
    months = {m["month"]: m for m in b.report["months"]}
    assert months["2027-02"]["status"] == "NoSettlement"
    assert months["2027-03"]["status"] == "Deleted" and "price" not in months["2027-03"]
    assert b.report["statistics"]["intraday"] == 1


def test_records_without_session_date_are_counted_not_used():
    stats = [stat(IDS[s], p, ts_ref=None) for s, p in SETTLE.items()]
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, definitions(), stats, interpolation="Linear")
    assert e.value.reason == "NoData" and "no session date" in str(e.value)


def test_no_settlement_on_the_date():
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", "2026-11-14", definitions(), statistics(),
                                interpolation="Linear")
    assert e.value.reason == "NoData" and "Saturday" in str(e.value)


def test_no_definitions():
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, [], statistics())
    assert e.value.reason == "NoData"


def test_unknown_product():
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("XX", AS_OF, definitions(), statistics())
    assert e.value.reason == "UnknownProduct" and "CL" in str(e.value)


def test_month_range_and_gap_refusal():
    b = dfc.build_curve_request("CL", AS_OF, definitions(), statistics(),
                                from_month="2027-03", to_month="2027-05", interpolation="Linear")
    assert [m["month"] for m in b.contract["months"]] == ["2027-03", "2027-04", "2027-05"]
    defs = [d for d in definitions() if d["raw_symbol"] != "CLH7"]
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, defs, statistics(), interpolation="Linear")
    assert e.value.reason == "MonthGap" and "2027-03" in str(e.value)


def test_gap_check_follows_the_listed_months_column():
    row = dict(dfc.load_products()["CL"], root="CL", listed_months="FGJKMNQUVXZ")  # no March
    defs = [d for d in definitions() if d["raw_symbol"] != "CLH7"]
    b = dfc.build_curve_request(row, AS_OF, defs, statistics(), interpolation="Linear")
    assert "2027-03" not in [m["month"] for m in b.contract["months"]]


def test_month_code_must_agree_with_maturity_month():
    defs = definitions()
    defs[2]["maturity_month"] = 2  # CLF7 says January
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, defs, statistics(), interpolation="Linear")
    assert e.value.reason == "BadRecords" and "CLF7" in str(e.value)


def test_two_futures_for_one_month_are_refused():
    defs = definitions() + [definition("CLZ6X", 2026, 12, "2026-11-20T19:30:00.000000000Z",
                                       iid=990000800)]
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, defs, statistics(), interpolation="Linear")
    assert e.value.reason == "AmbiguousMonth"


def test_last_definition_of_an_instrument_wins():
    defs = definitions() + [definition("CLK7", 2027, 5, "2027-04-19T19:30:00.000000000Z",
                                       ts_recv="2026-11-13T12:00:00.000000000Z", action="M")]
    b = dfc.build_curve_request("CL", AS_OF, defs, statistics(), interpolation="Linear")
    assert b.contract["months"][-1]["last_trade_date"] == "2027-04-19"


def test_expiration_date_in_the_exchange_time_zone():
    # 02:00 UTC is still the previous day in Chicago
    late = dfc.parse_ts("2026-11-21T02:00:00Z")
    assert dfc.expiration_to_last_trade_date(late, "America/Chicago").isoformat() == "2026-11-20"
    # a date-only value (00:00:00 UTC) keeps its UTC date
    midnight = dfc.parse_ts("2026-11-20T00:00:00.000000000Z")
    assert dfc.expiration_to_last_trade_date(midnight, "America/Chicago").isoformat() == "2026-11-20"
    assert dfc.parse_ts(str(late)) == late and dfc.parse_ts("2026-11-20T20:00:00-06:00") == late


def test_price_parsing():
    assert dfc.parse_price("60.430000000") == 60.43
    assert dfc.parse_price("60430000000") == 60.43
    assert dfc.parse_price(60430000000) == 60.43
    assert dfc.parse_price(None) is None
    assert dfc.parse_price("9223372036854775807") is None
    assert dfc.parse_price("-1250000000") == -1.25


def test_price_multiplier_column():
    row = dict(dfc.load_products()["CL"], root="CL", price_multiplier=0.01)
    b = dfc.build_curve_request(row, AS_OF, definitions(), statistics(),
                                from_month="2026-12", to_month="2027-01")
    assert [m["price"] for m in b.contract["months"]] == [0.5, 0.505]


def test_swapped_files_are_refused():
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, statistics(), definitions())
    assert e.value.reason == "BadRecords" and "swapped" in str(e.value)


def test_bad_inputs():
    for kw in ({"from_month": "2027-13"}, {"interpolation": "Cubic"},
               {"pricing_holidays": ["2026-02-30"]}, {"from_month": "2027-05", "to_month": "2027-01"}):
        with pytest.raises(dfc.CurveSourceError) as e:
            build(**kw)
        assert e.value.reason == "BadInput"


def test_query_windows():
    assert dfc.query_windows(AS_OF) == {"definition": ("2026-11-13", "2026-11-14"),
                                        "statistics": ("2026-11-13", "2026-11-17")}


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------

def _save(tmp_path, root="CL", date=AS_OF):
    names = dfc.saved_file_names(root, date)
    for schema, recs in (("definition", definitions()), ("statistics", statistics())):
        (tmp_path / names[schema]).write_text("".join(json.dumps(r) + "\n" for r in recs))


def _run(args, env=None):
    return subprocess.run([sys.executable, str(TOOL_DIR / "databento_futures_curve.py"), *args],
                          capture_output=True, text=True, env=env)


def test_cli_offline_request_and_contract(tmp_path):
    _save(tmp_path)
    out = _run(["CL", "--date", AS_OF, "--offline", str(tmp_path), "--interpolation", "Linear",
                "--pricing-holidays", "2026-11-26,2026-12-25", "--report", str(tmp_path / "r.json")])
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == build(pricing_holidays=["2026-11-26", "2026-12-25"]).request
    assert json.loads((tmp_path / "r.json").read_text())["months_priced"] == 4
    out = _run(["CL", "--date", AS_OF, "--offline", str(tmp_path), "--output", "contract",
                "--id", "MY_CL"])
    assert out.returncode == 0, out.stderr
    contract = json.loads(out.stdout)
    assert contract["id"] == "MY_CL" and len(contract["months"]) == 6


def test_cli_errors(tmp_path):
    out = _run(["CL", "--date", AS_OF, "--offline", str(tmp_path)])
    assert out.returncode == 2 and "file not found" in out.stderr
    out = _run(["XX", "--date", AS_OF, "--offline", str(tmp_path)])
    assert out.returncode == 2 and "[UnknownProduct]" in out.stderr


def test_cli_live_paths_without_key(tmp_path):
    env = {k: v for k, v in __import__("os").environ.items() if k != dfc.API_KEY_ENV}
    for mode in (["--estimate-cost"], ["--download", str(tmp_path)]):
        out = _run(["CL", "--date", AS_OF, *mode], env=env)
        assert out.returncode == 2 and "[NoApiKey]" in out.stderr, out.stderr


def test_cli_live_path_without_package_never_prints_the_key(tmp_path):
    import importlib.util
    if importlib.util.find_spec("databento") is not None:
        pytest.skip("databento installed: this test must not make a network call")
    key = "db-SYNTHETIC-NOT-A-KEY-0000"
    env = dict(__import__("os").environ, **{dfc.API_KEY_ENV: key})
    out = _run(["CL", "--date", AS_OF, "--estimate-cost"], env=env)
    assert out.returncode == 2 and "[PackageMissing]" in out.stderr
    assert key not in out.stdout + out.stderr


def test_vendor_errors_hide_the_key():
    class Err(Exception):
        http_status = 403
    e = dfc._vendor_error(Err("denied for db-SECRET"), "db-SECRET", "GLBX.MDP3")
    assert e.reason == "NotEntitled" and "db-SECRET" not in str(e)
    Err.http_status = 401
    assert dfc._vendor_error(Err("x"), "k", "GLBX.MDP3").reason == "KeyRejected"


# ---------------------------------------------------------------------------
# against the running engine
# ---------------------------------------------------------------------------

def test_engine_builds_the_request_and_keeps_the_settlements(client):
    b = build(pricing_holidays=["2026-11-26", "2026-12-25"])
    r = client.session.post(f"{client.base_url}/{client.ENDPOINTS['build_commodity_curves']}",
                            json=b.request)
    assert r.status_code == 200, r.text[:500]
    curve = r.json()["curves"][0]
    by_month = {m["month"]: m for m in curve["report"]["months"]}
    settled = {m["month"]: m["price"] for m in b.contract["months"] if "price" in m}
    assert set(by_month) == {m["month"] for m in b.contract["months"]}
    for month, price in settled.items():
        assert by_month[month]["source"] == "Quoted"
        assert by_month[month]["price"] == price
    for month in b.report["months_without_price"]:
        assert by_month[month]["source"] == "Interpolated"
    returned = {m["month"]: m for m in curve["contract"]["months"]}
    for month, price in settled.items():
        assert returned[month]["price"] == price
    assert curve["contract"]["pricing_calendar"] == "UnitedStatesNYSE"
    assert curve["contract"]["pricing_holidays"] == ["2026-11-26", "2026-12-25"]


# ---------------------------------------------------------------------------
# live paths with a fake client (no network): the account's readable range
# ---------------------------------------------------------------------------

class FakeRefusal(Exception):
    """Shaped like the databento package's BentoClientError (http_status, json_body)."""

    def __init__(self, message, case="dataset_unavailable_range", status=422):
        super().__init__(f"{status} {case}\n{message}")
        self.http_status = status
        self.json_body = {"detail": {"case": case, "message": message,
                                     "docs": "https://databento.com/pricing#cme"}}


def range_message(limit):
    return ("Part or all of your request for dataset 'GLBX.MDP3' requires a subscription "
            f"and/or license to access. Try again with an end time before {limit}.")


class FakeStore:
    def __init__(self, records):
        self.records = records

    def to_json(self, path, **kw):
        assert kw == {"pretty_px": True, "pretty_ts": True, "map_symbols": True}
        Path(path).write_text("".join(json.dumps(r) + "\n" for r in self.records))


class FakeClient:
    """Refuses any end after `limit` the way Databento refused it on a real account."""

    def __init__(self, limit=None, message=None, dataset_range=None, refusal=None, stats=None):
        self.limit, self.message, self.dataset_range, self.refusal = limit, message, dataset_range, refusal
        self.stats = stats if stats is not None else statistics()
        self.calls = []
        client = self

        class Timeseries:
            def get_range(self, **kw):
                client._check("get_range", kw)
                return FakeStore(definitions() if kw["schema"] == "definition" else client.stats)

        class Metadata:
            def get_cost(self, **kw):
                client._check("get_cost", kw)
                return {"definition": 0.25, "statistics": 1.5}[kw["schema"]]

            def get_dataset_range(self, **kw):
                client.calls.append(("get_dataset_range", None, None))
                if client.dataset_range is None:
                    raise FakeRefusal("not available", case="other", status=500)
                return client.dataset_range

        self.timeseries, self.metadata = Timeseries(), Metadata()

    def _check(self, what, kw):
        assert kw["stype_in"] == "parent" and kw["symbols"] == ["CL.FUT"] and kw["dataset"] == "GLBX.MDP3"
        self.calls.append((what, kw["schema"], kw["end"]))
        if self.refusal is not None:
            raise self.refusal
        if self.limit and dfc.parse_ts(kw["end"]) > dfc.parse_ts(self.limit):
            raise FakeRefusal(self.message if self.message is not None else range_message(self.limit))


def test_full_window_is_read_without_retry(tmp_path):
    fake = FakeClient()
    saved = dfc.download_records("CL", AS_OF, tmp_path, client=fake)
    assert [c[2] for c in fake.calls] == ["2026-11-14", "2026-11-17"]
    assert saved["windows"]["statistics"] == {"window_start": AS_OF, "window_end_requested": "2026-11-17",
                                             "window_end_used": "2026-11-17"}
    assert dfc.read_window(tmp_path, "CL", AS_OF) == saved["windows"]
    b = dfc.build_curve_request("CL", AS_OF, dfc.read_records(saved["definition"]),
                                dfc.read_records(saved["statistics"]), interpolation="Linear",
                                query_windows_used=saved["windows"])
    assert b.request == build().request and b.report["warnings"] == []
    assert "reason" not in b.report["statistics"]


def test_refused_range_is_retried_once_with_the_named_limit(tmp_path):
    limit = "2026-11-15T20:03:40.787707000Z"
    fake = FakeClient(limit=limit)
    saved = dfc.download_records("CL", AS_OF, tmp_path, client=fake)
    assert [(c[1], c[2]) for c in fake.calls] == [
        ("definition", "2026-11-14"), ("statistics", "2026-11-17"), ("statistics", limit)]
    w = saved["windows"]["statistics"]
    assert (w["window_end_requested"], w["window_end_used"], w["reason"]) == ("2026-11-17", limit,
                                                                            "AccountRange")
    b = dfc.build_curve_request("CL", AS_OF, dfc.read_records(saved["definition"]),
                                dfc.read_records(saved["statistics"]), interpolation="Linear",
                                query_windows_used=dfc.read_window(tmp_path, "CL", AS_OF))
    assert b.request == build().request
    assert b.report["statistics"]["window_end_used"] == limit
    assert b.report["statistics"]["reason"] == "AccountRange" and b.report["warnings"] == []
    assert dfc.window_note(saved["windows"]) == [
        f"statistics window shortened to the account's readable range: end {limit} instead of 2026-11-17"]


def test_shortened_window_close_to_the_session_warns_and_names_the_limit(tmp_path):
    limit = "2026-11-14T03:00:00.000000000Z"
    prelim = [stat(IDS[s], p, flags=2) for s, p in SETTLE.items()]   # preliminary only
    saved = dfc.download_records("CL", AS_OF, tmp_path, client=FakeClient(limit=limit, stats=prelim))
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.build_curve_request("CL", AS_OF, dfc.read_records(saved["definition"]),
                                dfc.read_records(saved["statistics"]), interpolation="Linear",
                                query_windows_used=saved["windows"])
    assert e.value.reason == "NoData"
    assert f"readable range ended at {limit}" in str(e.value) and "published after it" in str(e.value)
    b = dfc.build_curve_request("CL", AS_OF, dfc.read_records(saved["definition"]),
                                dfc.read_records(saved["statistics"]), interpolation="Linear",
                                accept_preliminary=True, query_windows_used=saved["windows"])
    (warning,) = b.report["warnings"]
    assert limit in warning and "final settlement may be published after it" in warning


def test_session_inside_the_unreadable_range(tmp_path):
    fake = FakeClient(limit="2026-11-13T00:00:00.000000000Z")
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.download_records("CL", AS_OF, tmp_path, client=fake)
    assert e.value.reason == "OutsideAccountRange"
    assert "newest readable time for this key is 2026-11-13T00:00:00.000000000Z" in str(e.value)
    assert "try an earlier date" in str(e.value)
    assert len(fake.calls) == 1  # no retry


def test_refusal_without_a_limit(tmp_path):
    fake = FakeClient(limit="2026-11-15T00:00:00Z", message="requires a subscription and/or license")
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.download_records("CL", AS_OF, tmp_path, client=fake)
    assert e.value.reason == "OutsideAccountRange" and "could not be read" in str(e.value)
    assert ("get_dataset_range", None, None) in fake.calls
    # the dataset range, when it names an earlier end, is used instead
    limit = "2026-11-15T00:00:00.000000000Z"
    fake = FakeClient(limit=limit, message="requires a subscription and/or license",
                      dataset_range={"start": "2018-05-01T00:00:00.000000000Z",
                                     "schema": {"statistics": {"end": limit}}})
    saved = dfc.download_records("CL", AS_OF, tmp_path, client=fake)
    assert saved["windows"]["statistics"]["window_end_used"] == limit


def test_other_vendor_errors_are_not_retried(tmp_path):
    fake = FakeClient(refusal=FakeRefusal("no licence", case="auth", status=403))
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.download_records("CL", AS_OF, tmp_path, client=fake)
    assert e.value.reason == "NotEntitled" and len(fake.calls) == 1


def test_cost_estimate_follows_the_same_path():
    limit = "2026-11-15T20:03:40.787707000Z"
    fake = FakeClient(limit=limit)
    cost = dfc.estimate_cost("CL", AS_OF, client=fake)
    assert cost["total"] == 1.75 and cost["windows"]["statistics"]["window_end_used"] == limit
    assert [c[2] for c in fake.calls] == ["2026-11-14", "2026-11-17", limit]
    with pytest.raises(dfc.CurveSourceError) as e:
        dfc.estimate_cost("CL", AS_OF, client=FakeClient(limit="2026-11-12T00:00:00Z"))
    assert e.value.reason == "OutsideAccountRange"


def test_placeholder_source_reports_the_shortened_window(tmp_path, monkeypatch):
    import placeholders
    from databento_source import DatabentoSource
    limit = "2026-11-14T03:00:00.000000000Z"
    monkeypatch.setattr(dfc, "_client", lambda: (FakeClient(limit=limit), "k"))
    req = {"pricing": {"as_of_date": AS_OF},
           "curves": [{"contract": {"$databento": {"product": "CL"}}, "interpolation": "Linear"}]}
    out = placeholders.resolve_request(req, {"databento": DatabentoSource.download(tmp_path)})
    vendor = out.report["placeholders"][0]["vendor"]
    assert vendor["statistics_window"] == {"window_end_requested": "2026-11-17",
                                           "window_end_used": limit, "reason": "AccountRange"}
    assert limit in vendor["warnings"][0]
