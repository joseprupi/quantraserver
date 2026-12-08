"""Databento as a placeholder source (`$databento`) for `placeholders.resolve_request`.

Provides a commodity futures contract: the contract block
`databento_futures_curve.build_curve_request` writes from the product's
futures settlements on a date, as two kinds:

  * KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE (pricing.commodity.contracts[i]):
    a finished contract; refused (IncompleteContract, naming the months) if
    any live month of the range has no settlement. No gap is ever filled.
  * KIND_COMMODITY_FUTURES_CONTRACT (the contract of a curve build): months
    without a settlement are left without a price for the engine to fill.

Parameters of `{"$databento": {...}}`:

    product             required; a root of products.json (CL, NG)
    date                session date YYYY-MM-DD; default the request's pricing.as_of_date
    from_month          first delivery month YYYY-MM (included)
    to_month            last delivery month YYYY-MM (included)
    id                  contract id (default: the product table's contract_id)
    pricing_holidays    list of dates that are not pricing days
    accept_preliminary  use a preliminary settlement when there is no final one (default false)

Any other parameter is refused. The curve build around the placeholder
decides the gap check: its `interpolation` and `extrapolate_flat` are read
exactly as `build_curve_request` reads them (a build with `average_quotes`
skips the check: the engine solves those months); a `basis` build is
refused (the settlements are outright prices, not a basis).

Three ways to get the records, one per constructor:

    DatabentoSource.offline(dir)        saved <ROOT>_<DATE>_definition.jsonl / _statistics.jsonl
    DatabentoSource.download(dir)       queries Databento (DATABENTO_API_KEY, `databento`
                                        package imported lazily), saves the two files in dir
    DatabentoSource.from_records(get)   records in memory: a mapping {(root, date):
                                        {"definition": [...], "statistics": [...]}} or a callable
                                        get(root, date) -> such a dict
"""

from __future__ import annotations

import collections
from pathlib import Path
from typing import Callable, Mapping, Optional, Union

import databento_futures_curve as dfc
from placeholders import (KIND_COMMODITY_FUTURES_CONTRACT, KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE,
                          ProvideContext, Provided, SourceRefusal)

PARAMS = ("product", "date", "from_month", "to_month", "id", "pricing_holidays",
          "accept_preliminary")


class DatabentoSource:
    name = "databento"
    kinds = frozenset({KIND_COMMODITY_FUTURES_CONTRACT, KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE})

    def __init__(self, mode: str, *, directory: Optional[Path] = None,
                 records: Union[Mapping, Callable, None] = None, products: Optional[dict] = None):
        self.mode = mode
        self.directory = Path(directory) if directory is not None else None
        self.records = records
        self.products = products if products is not None else dfc.load_products()
        self._cache = {}

    @classmethod
    def offline(cls, directory, products=None):
        return cls("offline", directory=directory, products=products)

    @classmethod
    def download(cls, directory, products=None):
        return cls("download", directory=directory, products=products)

    @classmethod
    def from_records(cls, records, products=None):
        return cls("records", records=records, products=products)

    # -- parameters ---------------------------------------------------------

    def _params(self, params: dict, context: ProvideContext) -> dict:
        unknown = sorted(set(params) - set(PARAMS))
        if unknown:
            raise SourceRefusal("BadInput", f"unknown parameters {unknown}; known: {', '.join(PARAMS)}")
        if not isinstance(params.get("product"), str):
            raise SourceRefusal("BadInput", "parameter 'product' (a product root) is required")
        date = params.get("date", context.as_of_date)
        if not date:
            raise SourceRefusal(
                "NoDate", "no date: give the placeholder a 'date' or the request a pricing.as_of_date")
        holidays = params.get("pricing_holidays", [])
        if not isinstance(holidays, list):
            raise SourceRefusal("BadInput", "parameter 'pricing_holidays' must be a list of dates")
        if not isinstance(params.get("accept_preliminary", False), bool):
            raise SourceRefusal("BadInput", "parameter 'accept_preliminary' must be true or false")
        try:
            root, row = dfc.product_row(params["product"], self.products)
        except dfc.CurveSourceError as e:
            raise SourceRefusal(e.reason, str(e)) from None
        return {"root": root, "row": row, "date": str(date), "holidays": holidays}

    # -- records ------------------------------------------------------------

    def _load(self, root: str, date: str) -> dict:
        key = (root, date)
        if key in self._cache:
            return self._cache[key]
        if self.mode == "records":
            got = self.records(root, date) if callable(self.records) else self.records.get(key)
            if got is None:
                raise SourceRefusal("NoData", f"no records given for {root} on {date}")
            recs = {"definition": list(got["definition"]), "statistics": list(got["statistics"]),
                    "windows": got.get("windows")}
        else:
            if self.mode == "download":
                dfc.download_records(root, date, self.directory, self.products)
            names = dfc.saved_file_names(root, date)
            recs = {}
            for schema, name in names.items():
                path = self.directory / name
                if not path.is_file():
                    raise SourceRefusal("BadInput", f"{schema} file not found: {path}")
                recs[schema] = dfc.read_records(path)
            recs["windows"] = dfc.read_window(self.directory, root, date)
        self._cache[key] = recs
        return recs

    # -- Source interface ---------------------------------------------------

    def provide(self, kind: str, params: dict, context: ProvideContext) -> Provided:
        p = self._params(params, context)
        build_around = context.container
        complete = kind == KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE
        if complete:
            build_around = {}
        if "basis" in build_around:
            raise SourceRefusal(
                "BadPosition", "a basis build's contract is quoted as a basis; this source gives "
                               "outright settlements")
        try:
            recs = self._load(p["root"], p["date"])
            build = dfc.build_curve_request(
                p["root"], p["date"], recs["definition"], recs["statistics"],
                from_month=params.get("from_month"), to_month=params.get("to_month"),
                interpolation=build_around.get("interpolation"),
                extrapolate_flat=bool(build_around.get("extrapolate_flat", False)),
                pricing_holidays=p["holidays"], contract_id=params.get("id"),
                accept_preliminary=params.get("accept_preliminary", False),
                require_buildable=not complete and not build_around.get("average_quotes"),
                query_windows_used=recs.get("windows"),
                products=self.products)
        except dfc.CurveSourceError as e:
            raise SourceRefusal(e.reason, str(e)) from None
        r = build.report
        if complete and r["months_without_price"]:
            self._refuse_incomplete(build)
        statuses = collections.Counter(m["status"] for m in r["months"])
        report = {
            "filled": {
                "contract_id": build.contract["id"],
                "months": [m["month"] for m in build.contract["months"]],
                "months_priced": r["months_priced"],
                "months_without_price": r["months_without_price"],
            },
            "vendor": {
                "vendor": "Databento",
                "mode": self.mode,
                "dataset": r["dataset"],
                "parent_symbol": r["parent_symbol"],
                "session_date": r["as_of_date"],
                "settlements": dict(statuses),
            },
        }
        stat_window = (recs.get("windows") or {}).get("statistics") or {}
        if stat_window.get("reason") == "AccountRange":
            report["vendor"]["statistics_window"] = {
                k: stat_window[k] for k in ("window_end_requested", "window_end_used", "reason")}
        if r["warnings"]:
            report["vendor"]["warnings"] = r["warnings"]
        if p["date"] != context.as_of_date:
            report["vendor"]["date_differs_from_as_of_date"] = context.as_of_date
        return Provided(value=build.contract, report=report)

    @staticmethod
    def _refuse_incomplete(build):
        months = build.contract["months"]
        missing = build.report["months_without_price"]
        last_settled = max(m["month"] for m in months if "price" in m)
        shown = ", ".join(missing[:5]) + (f" and {len(missing) - 5} more" if len(missing) > 5 else "")
        after = [m for m in missing if m > last_settled]
        hint = "with an `interpolation`" + (
            " and `extrapolate_flat: true` (months after the last settled one, "
            f"{last_settled})" if after else "")
        raise SourceRefusal(
            "IncompleteContract",
            f"{len(missing)} live months have no settlement ({shown}); a finished contract in "
            f"pricing.commodity.contracts needs a price for every month, and no gap is filled: "
            f"put the placeholder in pricing.commodity.curve_builds[] as the `contract` of a build "
            f"{hint}, or narrow the range with `to_month`")

    def estimate_cost(self, kind: str, params: dict, context: ProvideContext):
        p = self._params(params, context)
        if self.mode != "download":
            return f"{p['root']} {p['date']}", 0.0
        try:
            cost = dfc.estimate_cost(p["root"], p["date"], self.products)
        except dfc.CurveSourceError as e:
            raise SourceRefusal(e.reason, str(e)) from None
        return f"{p['root']} {p['date']}", cost["total"]
