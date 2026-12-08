# Market data: placeholders in requests, commodity curves from Databento

`databento_futures_curve.py` turns Databento's end-of-day futures
settlements of one CME Globex product on one date into a
`POST /build-commodity-curves` request: the product's futures contract
(`CommodityContractSpec`: `id`, `pricing_calendar`, `pricing_holidays`,
`months[]{month, last_trade_date, price}`) wrapped in the request, or the
contract alone. The engine's response is the contract with every live month
priced, ready to paste into `pricing.commodity.contracts` of a
`/price-commodity-swap` request (see `docs/http-api.md`, sections "Commodity
swaps" and "Commodity curves from futures quotes").

The engine does not call Databento and knows nothing about it: this is a
client-side tool whose output is an ordinary request.

**You need your own Databento account, an API key and a licence for the
CME Globex dataset (GLBX.MDP3).** The saved Databento files and everything
the tool writes from them (the request, the contract, the report) contain
licensed market data: keep them to yourself, do not publish them and do not
commit them to this or any other repository.

Python 3 standard library only, except the two live modes (`--download`,
`--estimate-cost`), which need `pip install databento`. The package is
imported only there; nothing else in the repository depends on it.

## Products

One row per product in `products.json`; adding a product is a row:

| Column | CL | NG | Meaning |
| --- | --- | --- | --- |
| `dataset` | `GLBX.MDP3` | `GLBX.MDP3` | Databento dataset queried. |
| `parent_symbol` | `CL.FUT` | `NG.FUT` | Databento parent symbol (`stype_in=parent`): every instrument of the product; the tool keeps the outright futures. |
| `contract_id` | `CL` | `NG` | The contract's `id` in the request (`--id` overrides). |
| `pricing_calendar` | `UnitedStatesNYSE` | `UnitedStatesNYSE` | Engine `Calendar` written as `pricing_calendar` (see below). |
| `listed_months` | `FGHJKMNQUVXZ` | `FGHJKMNQUVXZ` | Month codes of the listed months. Between the first and the last month written, a listed month without a futures definition is refused (`MonthGap`), never skipped: a month left out changes which month a swap's `nearby` reads. |
| `price_multiplier` | `1` | `1` | Factor on the decoded settlement price (1 = as Databento delivers it). |
| `expiration_timezone` | `America/Chicago` | `America/Chicago` | The calendar date of the definition's `expiration` in this zone is the month's `last_trade_date`. An expiration at exactly 00:00:00 UTC is read as a date-only value and keeps its UTC date. |

There is no unit and no currency: the engine request has neither, by
design. A CL price is whatever unit Databento delivers it in (US dollars per
barrel on the exchange); the caller picks the matching `discounting_curve`
in the swap request.

**Calendar.** Databento gives no holidays. `UnitedStatesNYSE` (QuantLib's
NYSE calendar) is the closest engine calendar to the days CME energy
futures settle: its 2026 holidays include Presidents' Day, Good Friday,
Thanksgiving and Christmas, days for which CME notices say no NYMEX
settlement is disseminated (Good Friday: not a NYMEX delivery or payment
day); it does not include Columbus Day and Veterans Day. This was checked
only against summaries of the CME 2026 holiday notices, not the notices
themselves nor a full list of settlement days; CME publishes its own holiday
schedule each year, and special closures may differ. Pass exchange holidays
that the calendar lacks with `--pricing-holidays`; the tool never adds any
itself. The calendar matters only for a swap's pricing days and average
quotes, not for the fill of months between settlements (calendar days).

## Usage

```bash
export DATABENTO_API_KEY=...          # only for the two live modes; never printed or saved

# 1. Cost of the two queries, nothing downloaded
python3 tools/market_data/databento_futures_curve.py CL --date 2026-11-13 --estimate-cost

# 2. Download the two responses into a private directory and build the request
python3 tools/market_data/databento_futures_curve.py CL --date 2026-11-13 \
    --download ~/private/databento --interpolation Linear --out cl_2026-11-13_request.json \
    --report cl_2026-11-13_report.json

# 3. Offline: build again from the saved files (no key, no network, no package)
python3 tools/market_data/databento_futures_curve.py CL --date 2026-11-13 \
    --offline ~/private/databento --interpolation Linear --extrapolate-flat \
    --from-month 2027-01 --to-month 2028-12 \
    --pricing-holidays 2026-11-26,2026-12-25 --out cl_request.json

# The contract alone (for pricing.commodity.contracts, or to edit by hand)
python3 tools/market_data/databento_futures_curve.py NG --date 2026-11-13 \
    --offline ~/private/databento --output contract

# Post it
curl -s -X POST http://localhost:8080/build-commodity-curves \
     -H 'Content-Type: application/json' --data @cl_request.json
```

Options: `--from-month` / `--to-month` (YYYY-MM, both included; default
every live month), `--interpolation` (`Linear`, `LogLinear`, `BackwardFlat`,
`ForwardFlat`, `KrugerCubic`, `NaturalCubic`), `--extrapolate-flat`,
`--pricing-holidays` (comma-separated or `@file` with a JSON list or one
date per line), `--id`, `--accept-preliminary`, `--output request|contract`,
`--out`, `--report`, `--products` (another table).

A request needs `--interpolation` as soon as a live month has no
settlement, and `--extrapolate-flat` when such a month lies before the
first or after the last settled one; the tool refuses earlier than the
engine would (`NeedsInterpolation`, `NeedsExtrapolation`). `--output
contract` writes the contract with the gaps.

The report (`--report`) is not part of any request: per month the raw
symbol, instrument id, `expiration`, `last_trade_date`, price, `stat_flags`,
status (`Final`, `Preliminary`, `PreliminaryOnly`, `NoSettlement`,
`Deleted`) and how many settlement records were seen; and counts of the
records skipped (spreads, other statistics, other session dates, intraday,
no session date). Compare it with the exchange's published settlements and
last trading days before using a curve.

## What is read

Two queries, both on the product's dataset with its parent symbol and
`stype_in=parent`:

| Schema | Window (UTC, end exclusive) | Used |
| --- | --- | --- |
| `definition` | the as-of date, one day | Outright futures only (`instrument_class` `F`; spreads `S`, options and user-defined instruments dropped; the last definition of each instrument wins; `security_update_action` `D` dropped). `month` = `maturity_year`-`maturity_month` (checked against the month code in `raw_symbol`); `last_trade_date` from `expiration`. Futures whose last trading date is before the as-of date are dropped. |
| `statistics` | the as-of date and the next 3 days | `stat_type` 3 (settlement price) with `ts_ref`'s date (UTC) = the as-of date, intraday settlements (`stat_flags` bit 3) dropped. Per instrument, the latest final one (`stat_flags` bit 0) by `ts_recv`; a preliminary one only with `--accept-preliminary`; a later delete (`update_action` 2) clears it. |

A month without such a settlement (CME publishes none for an instrument
without open interest or volume) is written without `price`. No price is
ever filled, carried forward from another date, or taken from another
statistic.

### Recent dates and account type

The full windows above are always asked for first. Databento may refuse
part of a range the account may not read (for example data newer than
about 24 hours without a subscription or licence for the dataset: a `422`
`dataset_unavailable_range` naming "an end time before <timestamp>"). The
tool then takes that limit (from the error's structured detail if present,
else from its message, else from `metadata.get_dataset_range`) and asks
once more with the end clamped to it; it never loops. A shortened window
is said in one line on the command line, in the report
(`statistics.window_end_requested`, `window_end_used`, `reason:
AccountRange`; also saved as `<ROOT>_<DATE>_window.json` beside the
records, so an offline rebuild knows) and in a placeholder's vendor facts.
If the shortened window ends less than 6 hours after the end of the session
date, the report warns that the final settlement may be published after
it; the rule does not change (final settlements only unless
`--accept-preliminary`), and when nothing final is found the `NoData` error
names the account's limit. If the session date itself is past the limit,
the tool stops with `OutsideAccountRange` and the newest readable time:
try an earlier date. The cost estimate follows the same path. The tool
never guesses the account type.

Refusals (exit code 2, `error [Reason]: ...` on stderr; `CurveSourceError.reason`
in the library): `NoApiKey`, `PackageMissing`, `KeyRejected` (HTTP 401),
`NotEntitled` (HTTP 403), `OutsideAccountRange` (the session date is past the
account's readable range, above), `VendorError` (any other Databento error, its
message with the key masked), `UnknownProduct`, `BadInput`, `BadRecords`
(not JSON lines, swapped files, a definition without maturity or
expiration, month code disagreeing with the maturity month, last trading
dates not ascending), `NoData` (no futures definition, or no settlement for
the session: weekend, exchange holiday, before the data start, not yet
published; the weekday is named), `MonthGap`, `AmbiguousMonth` (two outright
futures for one month), `NeedsInterpolation`, `NeedsExtrapolation`.

## Saved files (offline mode)

Offline mode reads `<DIR>/<ROOT>_<DATE>_definition.jsonl` and
`<DIR>/<ROOT>_<DATE>_statistics.jsonl`: Databento's `json` encoding, JSON
lines, one record per line. `--download` writes exactly these files (with
`DBNStore.to_json(path, pretty_px=True, pretty_ts=True, map_symbols=True)`).
To save them without the package, use Databento's HTTP API (the key is the
user name, empty password):

```bash
for schema in definition statistics; do
  end=2026-11-14; [ $schema = statistics ] && end=2026-11-17
  curl -s -u "$DATABENTO_API_KEY:" https://hist.databento.com/v0/timeseries.get_range \
       -d dataset=GLBX.MDP3 -d symbols=CL.FUT -d stype_in=parent -d schema=$schema \
       -d start=2026-11-13 -d end=$end \
       -d encoding=json -d pretty_px=true -d pretty_ts=true -d map_symbols=true \
       -o ~/private/databento/CL_2026-11-13_$schema.jsonl
done
```

The reader also accepts the raw encoding (prices as fixed-point integers of
1e-9, timestamps as nanoseconds since the epoch, with or without quotes) and
records with the header fields at top level instead of under `hd`. DBN
binary and CSV files are not read.

## Requests with placeholders

Instead of building a request around the tool's output, write a normal
Quantra request and put a placeholder where the market data goes: an object
with exactly one key `$<source>` whose value is the source's parameters.

A swap pricing request whose contract comes from Databento:

```json
{
  "pricing": {
    "as_of_date": "2026-11-13",
    "rates": {"curves": [ ...your discounting curve... ]},
    "commodity": {"contracts": [{"$databento": {"product": "CL", "id": "SYN_CL"}}]}
  },
  "swaps": [ ...legs reading contract_id "SYN_CL"... ]
}
```

```bash
python3 tools/market_data/resolve_request.py request.json --offline ~/private/databento \
    --out filled.json --report report.json --post http://localhost:8080/price-commodity-swap
python3 tools/market_data/resolve_request.py request.json --download ~/private/databento \
    --out filled.json
python3 tools/market_data/resolve_request.py request.json --estimate-cost
```

`resolve_request.py` (and `placeholders.resolve_request` in a program)
replaces every placeholder with the value its source provides and writes an
ordinary request. **The engine never sees a placeholder, a vendor name or a
key**: placeholders are resolved on the client, and a result that still
holds a `$` key is never returned. A request without placeholders comes
back unchanged.

**When the data has gaps.** A finished contract needs a price for every
live month, and the tool never fills one: if a month of the range has no
settlement on the date, a placeholder in `pricing.commodity.contracts` is
refused, naming the months. Put it instead as the `contract` of a curve
build, with the `interpolation` the engine should fill those months with
(and `extrapolate_flat` if they come after the last settled month), or
narrow the range with `to_month`:

```json
"commodity": {
  "curve_builds": [{"contract": {"$databento": {"product": "CL", "id": "SYN_CL"}},
                    "interpolation": "Linear"}]
}
```

The same works in a `/build-commodity-curves` request
(`"curves": [{"contract": {"$databento": {"product": "CL"}}, "interpolation": "Linear"}]`).

What a placeholder may stand for is fixed by where it is:

| Path | Request | Kind |
| --- | --- | --- |
| `pricing.commodity.contracts[i]` | `/price-commodity-swap` | a finished contract: every live month settled, or refused |
| `pricing.commodity.curve_builds[i].contract` | `/price-commodity-swap` | a contract being built: months without a settlement left to the engine |
| `curves[i].contract` | `/build-commodity-curves` | the same |

A placeholder anywhere else is refused with its path (`source 'databento'
cannot provide a value at pricing.commodity.spot_prices[0]`). An unknown `$source` is
refused naming the path and the known sources.

`$databento` parameters: `product` (required), `date` (default: the
request's `pricing.as_of_date`; with neither the placeholder is refused),
`from_month`, `to_month`, `id` (the contract id the swap legs name),
`pricing_holidays`, `accept_preliminary`. Any other parameter is refused.
The rules above apply unchanged. In `contracts` every live month of the
range must be settled. In a curve build they are read against the build
around the placeholder: its `interpolation` and `extrapolate_flat` decide
whether months without a settlement are acceptable (a build with
`average_quotes` leaves that check to the engine); a `basis` build is
refused.

The report lists each placeholder: path, source, parameters, the months
written and how many are settled, and the vendor facts (dataset, parent
symbol, session date, final / preliminary counts). It carries no prices.

**Adding a source.** A source is an object with a `name` (the key without
`$`), `kinds` (what it can provide; today
`placeholders.KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE` and
`KIND_COMMODITY_FUTURES_CONTRACT`) and
`provide(kind, params, context) -> Provided(value, report)`, raising
`SourceRefusal(reason, message)` when it cannot; optionally
`estimate_cost(kind, params, context) -> (key, usd)`. `context` gives the
path, the kind, the default date and a copy of the object around the
placeholder. Register it in the `sources` mapping
(`resolve_request(request, {"databento": ..., "other": OtherSource()})`
and in `make_sources` of `resolve_request.py`); `placeholders.py` does not
change and imports no source. A new kind of value (a spot price, a rate
curve) is one more row of `placeholders.POSITIONS`.

`DatabentoSource` has three constructors: `offline(dir)` (saved files),
`download(dir)` (live; key from `DATABENTO_API_KEY`, `databento` imported
only then; two placeholders of one product and date query once) and
`from_records(records)` (records in memory: a mapping
`{(root, date): {"definition": [...], "statistics": [...]}}` or a callable
`(root, date) -> that dict`).

The licence applies here too: you need your own Databento account and
licence, and the filled request, the report and the saved files contain
licensed data that you must not publish or commit.

## Library

```python
import sys; sys.path.insert(0, "tools/market_data")
import databento_futures_curve as dfc

build = dfc.build_curve_request(
    "CL", "2026-11-13",
    definitions=dfc.read_records(".../CL_2026-11-13_definition.jsonl"),
    statistics=dfc.read_records(".../CL_2026-11-13_statistics.jsonl"),
    from_month=None, to_month=None, interpolation="Linear", extrapolate_flat=False,
    pricing_holidays=(), contract_id=None, accept_preliminary=False)
build.request, build.contract, build.report
```

`definitions` / `statistics` are any iterables of record dicts, so records
fetched another way (already decoded) map the same. `product` may be a row
dict (`{"root": ..., <columns>}`) instead of a table root. Live helpers:
`estimate_cost(product, date)` and `download_records(product, date, dir)`.

## Databento facts the mapping relies on

From Databento's public documentation, **not checked against real
records** (no Databento data was read while writing this tool):

- statistics schema, `stat_type` 3 = settlement price, `price` fixed-point
  1e-9, `update_action` 1 add / 2 delete, null values = the type's maximum:
  <https://databento.com/docs/schemas-and-data-formats/statistics>;
- CME Globex settlements: `stat_flags` bit 0 final, bit 1 actual, bit 2
  trading tick, bit 3 intraday; `ts_ref` = the trading session date (CME tag
  5796, date precision, not to be localised); preliminary first, final
  later; no settlement for instruments without open interest or volume;
  futures spreads inside the futures parent symbol:
  <https://databento.com/docs/venues-and-datasets/glbx-mdp3>;
- definition fields (`expiration` = last eligible trade time, possibly date
  precision only; `instrument_class` letters; `maturity_year/month`;
  `security_update_action`; `user_defined_instrument`):
  <https://databento.com/docs/schemas-and-data-formats/instrument-definitions>;
- parent symbology `CL.FUT`, the outright filter and the "keep the last
  record per session" rule: <https://databento.com/docs/examples/futures/retrieving-oi-and-settlement-prices>;
- the JSON encoding (JSON lines; `hd` header; 64-bit integers as strings;
  `pretty_px` / `pretty_ts`): <https://databento.com/docs/api-historical/basics/encodings>,
  the HTTP `timeseries.get_range` reference and the `dbn` crate's JSON
  encoder;
- `metadata.get_cost` returns US dollars:
  <https://databento.com/docs/api-reference-historical/metadata/metadata-get-cost>.

The mapping has since been run on real records for both products on one
session date: whole strip returned, every month settled, the engine's curve
equal to the vendor's settlement for every month.

Not found in the documentation, and so assumptions (the run above is
consistent with them, but one date on one account is not a proof): how CME's `expiration` time of day maps to the exchange's last
trading day; whether a one-day `definition` query returns every listed
future (or only those whose definition changed that day); the scale of
CL/NG settlement prices (`price_multiplier` 1); the HTTP error codes for a
rejected key and a missing entitlement (taken as 401 and 403).

Unit tests: `tests/contract/databento_futures_curve_test.py` (synthetic
records in the documented shape; one test posts the result to the engine).
