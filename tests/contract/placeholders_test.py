"""Tests for the market data placeholders (tools/market_data/placeholders.py,
databento_source.py, resolve_request.py).

A normal request holds `{"$databento": {...}}` where a commodity contract
being built would go; the resolver replaces it with the contract the
Databento source writes from SYNTHETIC records (tests/contract/
databento_synthetic.py; no vendor data). The engine only ever sees the
filled request.

  * resolution (pure Python): a curve-build request and a swap pricing
    request based on examples/data/commodity_swap/
    synthetic_two_month_fixed_vs_front_month.json; two placeholders (CL and
    NG); the date default and override; every refusal; a second, fake
    source registered by the test (the extension point); the CLI offline;
  * against the running engine: the resolved curve build keeps the
    synthetic settlements, and the resolved swap request prices exactly as
    the same request with the contract written by hand, and as the
    request with the contract the curve endpoint returns pasted in.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys

import pytest

import databento_synthetic as syn
from databento_synthetic import AS_OF, PREVIOUS, REPO, TOOL_DIR

import databento_futures_curve as dfc  # noqa: E402
import placeholders as ph  # noqa: E402
from databento_source import DatabentoSource  # noqa: E402

SWAP_EXAMPLE = REPO / "examples" / "data" / "commodity_swap" / "synthetic_two_month_fixed_vs_front_month.json"


def records():
    return {(root, date): {"definition": syn.definitions(root), "statistics": syn.statistics(root, date)}
            for root, date in syn.SETTLE}


def sources():
    return {"databento": DatabentoSource.from_records(records())}


def curve_request(params=None, **build):
    build.setdefault("interpolation", "Linear")
    return {"pricing": {"as_of_date": AS_OF},
            "curves": [{"contract": {"$databento": params if params is not None else {"product": "CL"}}, **build}]}


def expected_contract(root="CL", date=AS_OF, **kw):
    return dfc.build_curve_request(root, date, syn.definitions(root), syn.statistics(root, date),
                                   interpolation="Linear", **kw).contract


def swap_request(contract):
    """The swap example with its contract moved into a curve build."""
    req = json.loads(SWAP_EXAMPLE.read_text())
    commodity = req["pricing"]["commodity"]
    assert [c["id"] for c in commodity["contracts"]] == ["SYN_CL"]
    commodity["contracts"] = []
    commodity["curve_builds"] = [{"contract": contract, "interpolation": "Linear"}]
    return req


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------

def test_generic_module_imports_no_source():
    imports = [line for line in (TOOL_DIR / "placeholders.py").read_text().splitlines()
               if line.startswith(("import ", "from "))]
    assert imports and not any("databento" in line for line in imports)


def test_databento_source_implements_the_interface():
    assert isinstance(DatabentoSource.from_records({}), ph.Source)


def test_curve_build_placeholder():
    req = curve_request({"product": "CL", "pricing_holidays": ["2026-12-25", "2026-11-26"]})
    before = copy.deepcopy(req)
    out = ph.resolve_request(req, sources())
    assert req == before  # input untouched
    assert out.request == {"pricing": {"as_of_date": AS_OF},
                           "curves": [{"contract": expected_contract(
                               pricing_holidays=["2026-11-26", "2026-12-25"]),
                               "interpolation": "Linear"}]}
    (row,) = out.report["placeholders"]
    assert row["path"] == "curves[0].contract" and row["source"] == "databento"
    assert row["kind"] == ph.KIND_COMMODITY_FUTURES_CONTRACT
    assert row["filled"] == {"contract_id": "CL",
                             "months": ["2026-12", "2027-01", "2027-02", "2027-03", "2027-04", "2027-05"],
                             "months_priced": 4, "months_without_price": ["2027-02", "2027-04"]}
    assert row["vendor"]["dataset"] == "GLBX.MDP3" and row["vendor"]["session_date"] == AS_OF
    assert row["vendor"]["settlements"] == {"Final": 4, "NoSettlement": 2}
    assert '"price":' not in json.dumps(row)  # no prices in the report


def test_swap_request_placeholder():
    req = swap_request({"$databento": {"product": "CL", "id": "SYN_CL"}})
    out = ph.resolve_request(req, sources())
    assert out.request == swap_request(expected_contract(contract_id="SYN_CL"))
    assert out.report["placeholders"][0]["path"] == "pricing.commodity.curve_builds[0].contract"


def test_two_placeholders_cl_and_ng():
    req = curve_request()
    req["curves"].append({"contract": {"$databento": {"product": "NG"}}, "interpolation": "Linear"})
    out = ph.resolve_request(req, sources())
    assert out.request["curves"][0]["contract"] == expected_contract("CL")
    assert out.request["curves"][1]["contract"] == expected_contract("NG")
    assert [r["path"] for r in out.report["placeholders"]] == ["curves[0].contract", "curves[1].contract"]


def test_date_default_and_override():
    out = ph.resolve_request(curve_request({"product": "CL", "date": PREVIOUS}), sources())
    contract = out.request["curves"][0]["contract"]
    assert {m["month"]: m.get("price") for m in contract["months"]} == {
        **syn.settled("CL", PREVIOUS)}
    vendor = out.report["placeholders"][0]["vendor"]
    assert vendor["session_date"] == PREVIOUS and vendor["date_differs_from_as_of_date"] == AS_OF
    # no as_of_date in the request: the placeholder's date is enough
    req = curve_request({"product": "CL", "date": AS_OF})
    del req["pricing"]
    assert ph.resolve_request(req, sources()).request["curves"][0]["contract"] == expected_contract()
    # the caller's override of the default date
    out = ph.resolve_request(curve_request(), sources(), as_of_date=PREVIOUS)
    assert out.report["placeholders"][0]["vendor"]["session_date"] == PREVIOUS


def test_no_placeholder_returns_the_request_unchanged():
    req = json.loads(SWAP_EXAMPLE.read_text())
    out = ph.resolve_request(req, sources())
    assert out.request == req and out.request is not req and out.report == {"placeholders": []}


def refused(req, reason, *fragments, srcs=None, **kw):
    with pytest.raises(ph.PlaceholderError) as e:
        ph.resolve_request(req, srcs or sources(), **kw)
    assert e.value.reason == reason, str(e.value)
    for f in fragments:
        assert f in str(e.value), str(e.value)
    return e.value


def test_refusals():
    refused({"curves": [{"contract": {"$othervendor": {}}}]}, "UnknownSource",
            "curves[0].contract", "'othervendor'", "known: databento")
    # a spot price, a field that is not a contract, the top level
    req = json.loads(SWAP_EXAMPLE.read_text())
    req["pricing"]["commodity"]["spot_prices"] = [{"$databento": {"product": "CL"}}]
    refused(req, "BadPosition",
            "source 'databento' cannot provide a value at pricing.commodity.spot_prices[0]")
    refused(curve_request(interpolation={"$databento": {"product": "CL"}}), "BadPosition",
            "at curves[0].interpolation")
    refused({"$databento": {"product": "CL"}}, "BadPosition", "at <request>")
    # malformed placeholders
    refused({"curves": [{"contract": {"$databento": {"product": "CL"}, "id": "X"}}]},
            "BadPlaceholder", "exactly one key", "curves[0].contract")
    refused({"curves": [{"contract": {"$databento": "CL"}}]}, "BadPlaceholder", "JSON object")
    # the source's own refusals, with the path
    refused(curve_request({}), "SourceRefused", "curves[0].contract", "'product'")
    refused(curve_request({"product": "CL", "unit": "bbl"}), "SourceRefused", "unknown parameters")
    refused(curve_request({"product": "XX"}), "SourceRefused", "[UnknownProduct]")
    req = curve_request()
    del req["pricing"]
    refused(req, "SourceRefused", "[NoDate]")
    refused(curve_request({"product": "CL", "date": "2026-11-14"}), "SourceRefused", "[NoData]")
    refused(curve_request(interpolation=None), "SourceRefused", "[NeedsInterpolation]",
            "2027-02, 2027-04")
    refused(curve_request({"product": "CL", "to_month": "2027-04"}), "SourceRefused",
            "[NeedsExtrapolation]", "2027-04")
    refused(curve_request(basis={"base": "CL2"}), "SourceRefused", "[BadPosition]", "basis")


def test_needs_checks_read_the_build_around_the_placeholder():
    out = ph.resolve_request(curve_request({"product": "CL", "to_month": "2027-04"},
                                           extrapolate_flat=True), sources())
    assert out.request["curves"][0]["extrapolate_flat"] is True
    # average quotes solve months: the source leaves the gaps to the engine
    out = ph.resolve_request(curve_request(interpolation=None, average_quotes=[{"price": 1.0}]),
                             sources())
    assert "price" not in out.request["curves"][0]["contract"]["months"][2]


def finished_swap_request(params):
    """The swap example with its finished contract replaced by a placeholder."""
    req = json.loads(SWAP_EXAMPLE.read_text())
    req["pricing"]["commodity"]["contracts"][0] = {"$databento": params}
    return req


def test_finished_contract_filled_when_every_month_is_settled():
    out = ph.resolve_request(
        finished_swap_request({"product": "CL", "id": "SYN_CL", "date": PREVIOUS}), sources())
    contract = out.request["pricing"]["commodity"]["contracts"][0]
    assert contract == dfc.build_curve_request("CL", PREVIOUS, syn.definitions("CL"),
                                               syn.statistics("CL", PREVIOUS),
                                               contract_id="SYN_CL").contract
    assert all("price" in m for m in contract["months"])
    row = out.report["placeholders"][0]
    assert row["path"] == "pricing.commodity.contracts[0]"
    assert row["kind"] == ph.KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE
    # a range whose months all settled on AS_OF
    out = ph.resolve_request(
        finished_swap_request({"product": "CL", "id": "SYN_CL", "to_month": "2027-01"}), sources())
    assert [m["price"] for m in out.request["pricing"]["commodity"]["contracts"][0]["months"]] == [
        50.0, 50.5]


def test_finished_contract_with_gaps_is_refused():
    e = refused(finished_swap_request({"product": "CL"}), "SourceRefused",
                "pricing.commodity.contracts[0]", "[IncompleteContract]", "2 live months",
                "(2027-02, 2027-04)", "curve_builds", "`interpolation`", "`to_month`")
    assert "extrapolate_flat" not in str(e)
    # a missing month after the last settled one: extrapolate_flat named too
    refused(finished_swap_request({"product": "CL", "to_month": "2027-04"}), "SourceRefused",
            "(2027-02, 2027-04)", "extrapolate_flat: true", "2027-03")


def mixed_request():
    """CL finished in `contracts`, NG built in `curve_builds` of the same swap request."""
    req = finished_swap_request({"product": "CL", "id": "SYN_CL", "date": PREVIOUS})
    req["pricing"]["commodity"]["curve_builds"] = [
        {"contract": {"$databento": {"product": "NG", "id": "SYN_NG"}}, "interpolation": "Linear"}]
    return req


def test_mixed_contracts_and_curve_builds():
    out = ph.resolve_request(mixed_request(), sources())
    assert [r["path"] for r in out.report["placeholders"]] == [
        "pricing.commodity.contracts[0]", "pricing.commodity.curve_builds[0].contract"]
    assert [r["kind"] for r in out.report["placeholders"]] == [
        ph.KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE, ph.KIND_COMMODITY_FUTURES_CONTRACT]
    ng = out.request["pricing"]["commodity"]["curve_builds"][0]["contract"]
    assert ng["id"] == "SYN_NG" and "price" not in ng["months"][2]


class FakeSource:
    """A second source, as a new vendor would be added: a name, kinds, provide."""
    name = "fake"
    kinds = frozenset({ph.KIND_COMMODITY_FUTURES_CONTRACT})

    def __init__(self, value=None):
        self.calls = []
        self.value = value

    def provide(self, kind, params, context):
        self.calls.append((kind, params, context))
        value = self.value or {"id": params["id"], "pricing_calendar": "WeekendsOnly",
                               "months": [{"month": "2027-01", "last_trade_date": "2026-12-21",
                                           "price": 1.0}]}
        return ph.Provided(value=value, report={"filled": {"months": 1}})


def test_a_second_source_is_one_registration():
    fake = FakeSource()
    req = curve_request()
    req["curves"].append({"contract": {"$fake": {"id": "F1"}}, "interpolation": "Linear"})
    out = ph.resolve_request(req, {**sources(), "fake": fake})
    assert out.request["curves"][1]["contract"]["id"] == "F1"
    (kind, params, context), = fake.calls
    assert kind == ph.KIND_COMMODITY_FUTURES_CONTRACT and params == {"id": "F1"}
    assert context.path == "curves[1].contract" and context.as_of_date == AS_OF
    assert context.container == {"interpolation": "Linear"}
    assert out.report["placeholders"][1]["source"] == "fake"


def test_a_value_with_a_dollar_key_is_never_returned():
    fake = FakeSource(value={"id": "F1", "months": [{"$other": {}}]})
    refused({"curves": [{"contract": {"$fake": {}}}]}, "Unresolved", "curves[0].contract",
            srcs={"fake": fake})


def test_estimate_cost_counts_one_query_once():
    req = curve_request()
    req["curves"].append({"contract": {"$databento": {"product": "CL", "id": "CL2"}},
                          "interpolation": "Linear"})
    cost = ph.estimate_request_cost(req, sources())
    assert [r["key"] for r in cost["placeholders"]] == [f"CL {AS_OF}", f"CL {AS_OF}"]
    assert [r["counted"] for r in cost["placeholders"]] == [True, False]


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------

def _save(directory):
    for (root, date), recs in records().items():
        names = dfc.saved_file_names(root, date)
        for schema in ("definition", "statistics"):
            (directory / names[schema]).write_text(
                "".join(json.dumps(r) + "\n" for r in recs[schema]))


def _run(args, stdin=None, env=None):
    return subprocess.run([sys.executable, str(TOOL_DIR / "resolve_request.py"), *args],
                          capture_output=True, text=True, input=stdin, env=env)


def test_cli_offline(tmp_path):
    _save(tmp_path)
    req = swap_request({"$databento": {"product": "CL", "id": "SYN_CL"}})
    (tmp_path / "req.json").write_text(json.dumps(req))
    out = _run([str(tmp_path / "req.json"), "--offline", str(tmp_path),
                "--report", str(tmp_path / "rep.json")])
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == swap_request(expected_contract(contract_id="SYN_CL"))
    assert json.loads((tmp_path / "rep.json").read_text())["placeholders"][0]["filled"][
        "months_priced"] == 4
    out = _run(["-", "--offline", str(tmp_path)], stdin=json.dumps(curve_request({"product": "ZZ"})))
    assert out.returncode == 2 and "[SourceRefused]" in out.stderr and "UnknownProduct" in out.stderr


def test_cli_estimate_cost_without_key():
    env = {k: v for k, v in __import__("os").environ.items() if k != dfc.API_KEY_ENV}
    out = _run(["-", "--estimate-cost"], stdin=json.dumps(curve_request()), env=env)
    assert out.returncode == 2 and "NoApiKey" in out.stderr


# ---------------------------------------------------------------------------
# against the running engine
# ---------------------------------------------------------------------------

def _post(client, product, request):
    r = client.session.post(f"{client.base_url}/{client.ENDPOINTS[product]}", json=request)
    assert r.status_code == 200, r.text[:500]
    return r.json()


def test_engine_curve_build_keeps_the_settlements(client):
    req = curve_request()
    req["curves"].append({"contract": {"$databento": {"product": "NG"}}, "interpolation": "Linear"})
    resolved = ph.resolve_request(req, sources()).request
    curves = _post(client, "build_commodity_curves", resolved)["curves"]
    for curve, root in zip(curves, ("CL", "NG")):
        months = {m["month"]: m for m in curve["report"]["months"]}
        for month, price in syn.settled(root).items():
            assert months[month]["source"] == "Quoted" and months[month]["price"] == price
        assert {m for m, r in months.items() if r["source"] == "Interpolated"} == {"2027-02", "2027-04"}


HAND_WRITTEN_CONTRACT = {
    "id": "SYN_CL", "pricing_calendar": "UnitedStatesNYSE",
    "months": [
        {"month": "2026-12", "last_trade_date": "2026-11-20", "price": 50.0},
        {"month": "2027-01", "last_trade_date": "2026-12-21", "price": 50.5},
        {"month": "2027-02", "last_trade_date": "2027-01-20"},
        {"month": "2027-03", "last_trade_date": "2027-02-22", "price": 51.5},
        {"month": "2027-04", "last_trade_date": "2027-03-22"},
        {"month": "2027-05", "last_trade_date": "2027-04-20", "price": 52.25},
    ]}


def test_engine_swap_prices_as_with_the_contract_written_by_hand(client):
    resolved = ph.resolve_request(swap_request({"$databento": {"product": "CL", "id": "SYN_CL"}}),
                                  sources()).request
    by_hand = swap_request(HAND_WRITTEN_CONTRACT)
    assert resolved == by_hand
    npv = _post(client, "commodity_swap", resolved)["swaps"][0]["npv"]
    assert npv == _post(client, "commodity_swap", by_hand)["swaps"][0]["npv"]
    # the same swap on the contract the curve endpoint returns, pasted in
    built = _post(client, "build_commodity_curves",
                  {"pricing": {"as_of_date": AS_OF},
                   "curves": [{"contract": HAND_WRITTEN_CONTRACT, "interpolation": "Linear"}]})
    pasted = json.loads(SWAP_EXAMPLE.read_text())
    pasted["pricing"]["commodity"]["contracts"] = [built["curves"][0]["contract"]]
    npv_pasted = _post(client, "commodity_swap", pasted)["swaps"][0]["npv"]
    assert npv_pasted == pytest.approx(npv, rel=1e-9, abs=1e-6)


HAND_WRITTEN_FINISHED = {
    "id": "SYN_CL", "pricing_calendar": "UnitedStatesNYSE",
    "months": [
        {"month": "2026-12", "last_trade_date": "2026-11-20", "price": 49.0},
        {"month": "2027-01", "last_trade_date": "2026-12-21", "price": 49.5},
        {"month": "2027-02", "last_trade_date": "2027-01-20", "price": 49.75},
        {"month": "2027-03", "last_trade_date": "2027-02-22", "price": 50.0},
        {"month": "2027-04", "last_trade_date": "2027-03-22", "price": 50.25},
        {"month": "2027-05", "last_trade_date": "2027-04-20", "price": 50.5},
    ]}


def test_engine_swap_with_a_finished_contract_placeholder(client):
    resolved = ph.resolve_request(
        finished_swap_request({"product": "CL", "id": "SYN_CL", "date": PREVIOUS}), sources()).request
    by_hand = json.loads(SWAP_EXAMPLE.read_text())
    by_hand["pricing"]["commodity"]["contracts"][0] = HAND_WRITTEN_FINISHED
    assert resolved == by_hand
    npv = _post(client, "commodity_swap", resolved)["swaps"][0]["npv"]
    assert npv == _post(client, "commodity_swap", by_hand)["swaps"][0]["npv"]


def test_engine_prices_the_mixed_request(client):
    resolved = ph.resolve_request(mixed_request(), sources()).request
    by_hand = json.loads(SWAP_EXAMPLE.read_text())
    by_hand["pricing"]["commodity"]["contracts"][0] = HAND_WRITTEN_FINISHED
    npv = _post(client, "commodity_swap", resolved)["swaps"][0]["npv"]
    assert npv == _post(client, "commodity_swap", by_hand)["swaps"][0]["npv"]
