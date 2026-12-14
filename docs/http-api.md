# HTTP API Contract

What the JSON gateway guarantees, independent of any single product. The
per-endpoint request and response shapes live in the generated OpenAPI spec
(`jsonserver/openapi/`).

## Request rules

- **`Content-Type: application/json` is required** on every POST. Anything else
  is `415`.
- **The body must be non-empty** and at most **10 MiB**. An empty or
  whitespace-only body is `400`; an oversized one is `413`.
- **Dates are ISO-8601 `YYYY-MM-DD`, exactly.** Slash formats and impossible
  dates (`2024-02-30`) are rejected with
  `Invalid date '<value>': expected YYYY-MM-DD`. Response dates are ISO too.
- **Omitted is not defaulted.** A field the product needs but the request does
  not carry is an error naming the field (`Schedule.calendar is required`) —
  never a silent zero, and never a silently chosen convention. This covers
  schedule and leg conventions, day counters, curve-helper quotes, product
  discriminators (`fra_type`, `cap_floor_type`, CDS `side`), and volatility
  specs. See `versioning.md` for the full list introduced in 0.2.0.
- **Presence, not sentinels, selects a variant.** Where several quote forms are
  accepted (`rate` / `price` / `spread` / `quote_id`), supply exactly the one
  you mean; supplying none is an error, and a genuine `0` is representable.

## Status codes

The gateway maps the engine's gRPC status onto HTTP:

| HTTP | When |
| --- | --- |
| `200` | Priced. List endpoints may still carry per-item errors in the body. |
| `400` | Invalid argument: missing required field, malformed date, or an unsupported combination of otherwise-valid fields. |
| `401` / `403` | Reserved; the shipped server does not authenticate. |
| `404` | Unknown route, or a referenced id (curve, model, volatility, credit curve, index, quote) that is not present in the request's `pricing` block. |
| `409` | Reserved. |
| `413` | Body over the 10 MiB cap, or a gRPC message over the transport cap. |
| `415` | `Content-Type` is not `application/json`. |
| `422` | Well-formed request the pricing engine could not evaluate — a QuantLib-level failure such as a degenerate schedule or an unbootstrappable curve. |
| `429` | Resource exhausted for a reason other than payload size: in particular, every worker is busy and the deployment limits calls in flight (`QUANTRA_MAX_REQUESTS`, see "Load control" below). Back off and send the call again. |
| `500` | Unexpected server fault. |
| `501` | A field or combination that is on the wire but not implemented. |
| `503` | No worker available. |
| `504` | The request's deadline or server-side budget expired (see `QUANTRA_REQUEST_BUDGET_MS` and "What stops at the deadline" in `configuration.md`). |

The distinction that matters most: **`400` means the request is wrong, `422`
means the request is well-formed but unpriceable.** Retrying either without
changing the payload will not help.

## Error body

Every non-2xx response is a JSON object:

```json
{
  "error": "Schedule.calendar is required",
  "code": 3,
  "code_name": "INVALID_ARGUMENT",
  "message": "Schedule.calendar is required"
}
```

`error` carries the real cause and is the field to read. `code` /
`code_name` are the underlying gRPC status, kept for compatibility;
`message` repeats `error`.

Some errors also carry `details`, an object of structured fields a program
can act on without reading the sentence (today only `/build-commodity-curves`,
see "Commodity curves from futures quotes", "Refused builds: details"). An
error without details has no `details` key.

A response is never shipped with a non-finite number in it: if a priced value
comes out as infinity or NaN (for example a discount factor that overflows on
a degenerate curve), the gateway answers `500` with
`{"error": "non-finite value in response at <path>"}` where `<path>` names the
field (`bonds[0].npv`, `results[0].series[0].values[1]`), and logs the same
line, instead of a `200` whose body carries a bare `inf` / `nan` token that
strict JSON parsers reject.

## Headers

| Header | Direction | Meaning |
| --- | --- | --- |
| `X-Quantra-Api-Version` | response | The served API version, from the `VERSION` file. Matches OpenAPI `info.version` and `GET /meta`. Present on every POST response, success or failure. |
| `X-Request-Id` | request → response | If you send one, it is sanitized (printable non-space ASCII, capped at 128 characters), forwarded to the engine as gRPC metadata, tagged onto every engine log line for that request, and echoed back. If you do not send one, none is echoed. |

Send an `X-Request-Id` on anything you may need to trace: it is the only way to
correlate a client-side failure with the engine log lines that produced it.

## Prices only: `price_only`

Every pricing endpoint with a trade list (bonds, swaps, FRAs, FX forwards,
cross-currency swaps, commodity swaps, structured notes, equity options,
caps/floors, swaptions, CDS, inflation swaps and caps/floors) takes an
optional top-level `price_only` (default `false`). Absent or `false`, the
response is the full one, unchanged. With `true` the response carries only
the prices:

```json
{"swaps": [], "npvs": [-1234.56, 789.01]}
```

| Field | Contents |
| --- | --- |
| the per-trade list (`swaps`, `bonds`, `fras`, `fx_forwards`, `notes`, `options`, `cap_floors`, `swaptions`, `cds_list`) | Present and empty. |
| `npvs` | One NPV per trade, in request order: the NPV the full response reports for that trade, bit for bit. Present only with `price_only`. |

Nothing else is returned: no flows (`include_flows`, `include_observations`
are ignored), no fair rates or spreads, no leg values, no bond yields,
durations or flows (`pricing.options.bond_pricing_details` /
`bond_pricing_flows`), no swaption greeks or rebump
(`swaption_pricing_details` / `swaption_pricing_rebump`, `include_diagnostics`),
no option greeks or implied volatilities, no structured-note diagnostics or
Greeks, no CDS fair spread or leg values, no ATM rates or caplet rows, no
echoes of the inputs used, no commodity curve builds or quote deltas. The
engine skips the work that feeds only those outputs (for example the leg
BPS of a swap, the implied-volatility solve of an equity option, the ATM
rate of a cap, the rebump curve builds of a swaption, the bump-and-reprice
runs of a structured note). A request the engine refuses is refused the same
way, with the same status and message, with or without `price_only`; the
checks of a structured note's `greeks` and `diagnostics` blocks still apply.

## Calendar holiday overrides

A request may carry its own holiday corrections in an optional
`calendar_overrides` field. The overrides apply while that request is processed
and are discarded afterwards: nothing is stored on the server, and every request
that needs an override must carry it. A request without the field behaves
exactly as before.

### Where the field goes

- **Inside `pricing`**, beside `as_of_date`, on every endpoint whose request has
  a `pricing` block (pricing, curve bootstrapping, calibration, sampling).
- **At the top level** of `/calendar-holidays`, `/calendar-advance` and
  `/calendar-business-days`, which have no `pricing` block.

The shape is the same in both places: a list with one entry per calendar.

| Field | Meaning |
| --- | --- |
| `calendar` | The calendar to override. Required. |
| `added_holidays` | Dates (`YYYY-MM-DD`) that must be holidays. Optional. |
| `removed_holidays` | Dates (`YYYY-MM-DD`) that must be business days. Optional. |

In a pricing request (only the relevant part of `pricing` is shown; the rest of
the block is unchanged). This one overrides two calendars:

```json
{
  "pricing": {
    "as_of_date": "2024-01-15",
    "calendar_overrides": [
      {
        "calendar": "TARGET",
        "added_holidays": ["2024-06-14"],
        "removed_holidays": ["2024-05-01"]
      },
      {
        "calendar": "UnitedKingdom",
        "added_holidays": ["2024-07-05"]
      }
    ]
  }
}
```

In a calendar request:

```json
{
  "calendar": "TARGET",
  "start_date": "2024-04-29",
  "end_date": "2024-06-21",
  "include_weekends": false,
  "calendar_overrides": [
    {
      "calendar": "TARGET",
      "added_holidays": ["2024-06-14"],
      "removed_holidays": ["2024-05-01"]
    }
  ]
}
```

Posted to `/calendar-holidays`, the returned `dates` include `2024-06-14` and no
longer include `2024-05-01`.

### Semantics

- `added_holidays` asserts "this date is a holiday"; `removed_holidays` asserts
  "this date is a business day".
- An override applies to **every use of that calendar in the request**: indices,
  curve helpers, schedules, and query grids. It cannot be scoped to one
  instrument or one curve.
- **An override that is already true is accepted and has no effect** — adding a
  date that is already a holiday (or a weekend), or removing a date that is
  already a business day. A client's override list therefore keeps working if a
  later server version already includes that holiday.
- An override for a calendar the request does not use is accepted. So are an
  entry with no dates and an empty list.

### Rejected requests

Each of these is a `400` whose message names the field path, including indexes
— for example
`pricing.calendar_overrides[0].removed_holidays[0]: 2024-06-15 is a weekend day; a weekend cannot be turned into a business day`.
On the calendar endpoints the path has no `pricing.` prefix.

- An entry without `calendar`.
- A date that does not parse as `YYYY-MM-DD`, or is outside the supported date
  range.
- The same date in both `added_holidays` and `removed_holidays` of one entry.
- A duplicate date inside one list.
- The same calendar in two entries.
- `BespokeCalendar` or `NullCalendar` as the `calendar`: these cannot be
  overridden.
- A weekend date in `removed_holidays`: a weekend cannot be turned into a
  business day.

The whole field is validated before anything is applied, and an invalid field
fails the whole request with `400` — including on endpoints that otherwise
report per-item errors inside a `200` response.

### Notes

- **`UnitedStates` and `UnitedStatesSettlement` are the same calendar.** An
  override on one applies to both, and listing both in one request is rejected
  as a duplicate. `UnitedStatesNYSE` and the other United States calendars are
  separate.
- **Fixings.** An added holiday can move an index fixing date. If it moves one
  before `as_of_date`, the request fails with the usual missing-fixing error
  (`422`) unless that fixing is supplied.
- **Query grids on `NullCalendar`.** A grid with `business_days_only` set and
  `NullCalendar` as its calendar uses a weekends-only calendar internally. To
  affect it, override `WeekendsOnly`.
- **Caching.** Cached curves and calibrations are kept per override set.
  Requests with different overrides never share a cached result, the order of
  entries and dates does not matter, and requests without overrides are
  unaffected.

### Suggested workflow

1. Fetch the server's holidays for the calendars and date range you care about
   from `/calendar-holidays`.
2. Compare them with your own calendar, client-side.
3. Send only the differences as `calendar_overrides` on each request.

To check the effect, call `/calendar-holidays`, `/calendar-advance` or
`/calendar-business-days` with the same overrides.

## Curve helpers and the valuation date

`DepositHelper`, `SwapHelper` and the other bootstrap pillars count their
settlement days from the request's `as_of_date` itself. Since QuantLib 1.44
that holds even when the as-of date is a holiday of the helper's calendar
(it used to be rolled to the next business day first, which gave the wrong
spot date). A deposit pillar with `fixing_days > 0` valued on such a holiday
then needs a fixing dated before the valuation date, and it needs it for the
helper's own internal index, which no request field can supply. The engine
rejects that pillar up front with a `400` that names it, the date, the
calendar and the two remedies, for example:

```
rates.curves['discount'].points[0] (DepositHelper): the evaluation date
2025-05-01 is not a business day of the helper's calendar TARGET and
fixing_days is 2, so the deposit's fixing date precedes the evaluation date
and the bootstrap would need a historical fixing the request cannot supply.
Value on a business day of TARGET, or set fixing_days: 0 on the DepositHelper
```

The date is not rolled silently. Either value on a business day of the
helper's calendar, or set `fixing_days: 0` on the deposit pillars (the fixing
then coincides with the spot date and nothing historical is needed). Deposit
pillars with `fixing_days: 0`, and every request valued on a business day,
are unaffected.

## FX spot market data

FX spot rates live in `pricing.fx.spots[]` and are referenced by id, the same
way curves and indices are: by the FX-implied curve helpers (`FxSwapHelper`,
`CrossCcyBasisHelper`) and by the FX forward product (`/price-fx-forward`).

| Field | Meaning |
| --- | --- |
| `id` | Identifier referenced by helpers and products. Required, unique within `pricing.fx.spots`. |
| `base_currency` | ISO 4217 code (three uppercase letters). One unit of it costs `rate` units of `quote_currency`. Required. |
| `quote_currency` | ISO 4217 code. Required; must differ from `base_currency`. |
| `rate` | Spot rate, quote units per base unit, for delivery on the spot date. Exactly one of `rate` / `quote_id`; must be positive. |
| `quote_id` | Entry of `pricing.quotes` carrying the rate instead of `rate`. That quote must have `quote_type: "Fx"` (see below). |
| `spot_days` | Spot lag in business days on the joint settlement calendar. Required; `>= 0`. |
| `settlement_calendars` | One or more calendars; a holiday in any of them is a holiday of the pair (QuantLib `JointCalendar`). Required, non-empty. |
| `business_day_convention` | Adjustment for a settlement date that falls on a holiday of the joint calendar. Required. |

```json
{
  "pricing": {
    "as_of_date": "2025-01-15",
    "fx": {
      "spots": [
        {
          "id": "EURUSD_SPOT",
          "base_currency": "EUR",
          "quote_currency": "USD",
          "rate": 1.0850,
          "spot_days": 2,
          "settlement_calendars": ["TARGET", "UnitedStatesSettlement"],
          "business_day_convention": "ModifiedFollowing"
        }
      ]
    }
  }
}
```

### Spot-date semantics

`rate` is the market spot: the rate for delivery on the spot date, which is
`spot_days` business days after `as_of_date` on the joint settlement calendar.
The engine never turns it into a valuation-date rate implicitly. Where a
conversion between the two currencies at the valuation date is needed, it is
computed from the spot and the two discount curves,

```
X = S * DF_quote(spot_date) / DF_base(spot_date)
```

which is the same algebra QuantLib's `FxSwapRateHelper` uses to reprice a
forward from the spot. Both discount curves are curves of the request, chosen
explicitly by the helper or product that uses the spot; the engine never picks
a curve or converts through a third currency.

### The pair's conventions are yours

The spot lag and the settlement calendars are per-pair market conventions
(T+2 for most pairs, T+1 for USD/CAD, USD/TRY and a few others; both
currencies' calendars, plus the USD calendar for crosses when the market
settles through USD). The engine keeps no convention table and infers nothing
from the currency codes: every spot states its own `spot_days` and
`settlement_calendars`, and a request that leaves them out is rejected
(`400` naming the field).

### `quote_id` and the rate bump

A spot given through `pricing.quotes` must use `"quote_type": "Fx"`. Quotes of
type `Curve` are shifted by the bump-and-reprice machinery
(`swaption_pricing_rebump`), and an FX spot must never move with a parallel
rate bump; a spot that references a `Curve` quote is rejected (`400`). FX
swap points, on the other hand, do move with rates and are ordinary `Curve`
quotes.

### Rejected requests

Each is a `400` naming the field: a missing `id`; `base_currency` equal to
`quote_currency`; a currency that is not three uppercase letters (a pair
string such as `"EURUSD"` is not a currency); both or neither of `rate` /
`quote_id`; a rate that is zero or negative; a `quote_id` whose quote is not
of type `Fx`; a missing or negative `spot_days`; an empty
`settlement_calendars`; a missing `business_day_convention`; the same `id`
twice. An unknown `quote_id` is a `404`, as for every other quote reference.

## Correlation matrices

Correlation matrices live in `pricing.correlations.matrices[]` and are
referenced by id from basket products (`StructuredNote.correlation_id`).
There is no correlation market: the matrix is an input (a historical estimate,
a dealer mark) and the engine only validates it. Like FX spots, the block is
parsed and validated on every request that carries it, whether or not a
product references a matrix, so a malformed block is a `400` on any endpoint.
`POST /calibrate-correlation` returns a matrix of this shape from price
histories (see "Correlation from price histories"); a structured note can
shift it uniformly with `correlation_markup`.

| Field | Meaning |
| --- | --- |
| `id` | Identifier referenced by products. Required, unique within `pricing.correlations.matrices`. |
| `labels` | Ids of the underlyings the rows/columns refer to, in matrix order (`EquityUnderlyingSpec.id`). Required; at least two, none empty, no duplicates. A product names its underlyings in its own order and receives the matrix permuted to match. |
| `values` | The matrix as a `QuoteMatrix2D`: `n_rows` = `n_cols` = number of labels, `values` row-major in label order. Entries may come from `pricing.quotes` through `quote_ids` (same length as `values`; a non-empty id replaces the inline entry, any quote type). Required. |

```json
{
  "pricing": {
    "as_of_date": "2025-01-15",
    "correlations": {
      "matrices": [
        {
          "id": "QUAD_INDEX_HIST_2Y",
          "labels": ["SMI", "SPX", "SX5E", "NKY"],
          "values": {
            "n_rows": 4,
            "n_cols": 4,
            "values": [
              1.00, 0.55, 0.80, 0.45,
              0.55, 1.00, 0.60, 0.50,
              0.80, 0.60, 1.00, 0.50,
              0.45, 0.50, 0.50, 1.00
            ]
          }
        }
      ]
    }
  }
}
```

### Validation

A matrix must be square with the label count as its dimension, symmetric,
with a unit diagonal, every entry in `[-1, 1]`, and positive semi-definite.
Symmetry and the unit diagonal are checked to `1e-12`; positive
semi-definiteness through the eigenvalues (QuantLib
`SymmetricSchurDecomposition`), which must all be `>= -1e-10`, so a
rank-deficient matrix such as `rho = 1` on every pair (eigenvalue 0) is
accepted. No repair is applied to the matrix as supplied.

### Rejected requests

Each is a `400` naming the matrix (by position, `correlations[i]`, with the
id appended) and the rule: a missing `id`; fewer than two labels, an empty or
duplicate label; `n_rows`/`n_cols` different from the label count; a `values`
(or `quote_ids`) length other than `n_rows * n_cols`; a non-finite entry or
one outside `[-1, 1]` (the entry is named by its pair of labels); a diagonal
entry other than 1; an asymmetric pair, e.g. `correlations[0].values: not
symmetric, (SPX, SX5E) = 0.61 but (SX5E, SPX) = 0.6 (matrix 'QUAD')`; a
matrix that is not positive semi-definite,
`correlations[QUAD]: not positive semi-definite (smallest eigenvalue -0.8)`;
the same `id` twice. An unknown `quote_id` is a `404`. A product that names a
label the matrix does not have is a `400` naming the label.

## FX swap helper

`FxSwapHelper` is a curve pillar (`pricing.rates.curves[].points[]`) that
bootstraps the discount curve of the **non-collateral** currency of a pair
from an FX swap point, given the spot and the discount curve of the
collateral currency (QuantLib `FxSwapRateHelper`). It is the standard way to
build the short end of a collateral-adjusted discount curve, for example a
EUR discount curve for USD-collateralised trades.

| Field | Meaning |
| --- | --- |
| `fx_points` | Forward points in price units of the pair (forward = spot + points, e.g. `0.0025` for 25 pips on EUR/USD). Exactly one of `fx_points` / `quote_id`. May be negative. |
| `quote_id` | Entry of `pricing.quotes` (`quote_type: "Curve"`) carrying the points instead of `fx_points`. |
| `tenor` | Forward tenor from the spot date (`{"n": 3, "unit": "Months"}`). Required. |
| `fx_spot` | Id of the `FxSpotSpec` in `pricing.fx.spots`. Required. The spot supplies the pair, the rate, the spot lag, the joint settlement calendar and the business-day convention of the pillar. |
| `end_of_month` | End-of-month rule for the forward date. Required. |
| `collateral_currency` | The currency whose discount curve is given. Required; must be `base_currency` or `quote_currency` of the spot. The curve being bootstrapped is the discount curve of the other currency. |
| `collateral_curve` | `{"id": ...}` of the collateral currency's discount curve, another curve of `pricing.rates.curves`. Required. |

```json
{
  "point_type": "FxSwapHelper",
  "point": {
    "fx_points": 0.00641,
    "tenor": {"n": 3, "unit": "Months"},
    "fx_spot": "EURUSD_SPOT",
    "end_of_month": false,
    "collateral_currency": "USD",
    "collateral_curve": {"id": "USD_SOFR_OIS"}
  }
}
```

The pillar reprices `S + points = S * DF_collateral(T) / DF_other(T)` with
both discount factors taken from the spot date. The collateral curve is a
dependency of the curve carrying the pillar: it is bootstrapped first
whatever the order of `pricing.rates.curves`, a reference to a curve that is
not in the request is a `404`, a reference to the curve being bootstrapped
itself is a `400`, and a cycle between curves is a `400`. The curve's cache
entry is keyed on the spot's full content (rate, pair, lag, calendars,
convention) as well as on the points and the collateral curve, so a change to
the spot is never served from a cached curve, while curves without FX pillars
are unaffected by the spot.

Rejected pillars (`400` naming the field): both or neither of `fx_points` /
`quote_id`; a missing `tenor`, `fx_spot`, `end_of_month`,
`collateral_currency` or `collateral_curve`; a `collateral_currency` that is
neither currency of the spot. An unknown `fx_spot`, `quote_id` or
`collateral_curve` is a `404`.

A complete example, with a QuantLib reference it is checked against, is
`examples/data/curves/curves_eur_usd_collateral_fxswap_short_end.json` (and
its `_quote_id` twin, which carries the points and the spot through
`pricing.quotes`).

## Cross-currency basis helper

`CrossCcyBasisHelper` is a curve pillar that bootstraps the discount curve of
**one** currency of a pair from a constant-notional cross-currency basis swap
(QuantLib `ConstNotionalCrossCurrencyBasisSwapRateHelper`): a base-currency
floating leg against a quote-currency floating leg, notional 1 in each
currency exchanged at the start and at the end, the basis spread added to one
leg. It is the long end of a collateral-adjusted discount curve; `FxSwapHelper`
pillars are its short end, and the two combine on one curve (see
`examples/data/curves/curves_eur_usd_collateral_full.json`).

| Field | Meaning |
| --- | --- |
| `spread` | Basis spread, decimal (`-0.0015` = -15 bp), added to the leg chosen by `spread_on_base_leg`. Exactly one of `spread` / `quote_id`. May be negative. |
| `quote_id` | Entry of `pricing.quotes` (`quote_type: "Curve"`, it moves with rates) carrying the spread instead of `spread`. |
| `tenor` | Swap tenor from the settlement date. Required. |
| `fx_spot` | Id of the `FxSpotSpec`. Required. It names the pair (`base_index` must be in its `base_currency`, `quote_index` in its `quote_currency`) and supplies the settlement lag (`spot_days`). Its rate does not enter the bootstrap (constant notional, see below) and its calendars are not used: the schedule follows the helper's own `calendar`. |
| `base_index`, `quote_index` | Forwarding indices of the two legs (`IndexDef` ids), IBOR or overnight. Required; each index's `currency` must equal the corresponding currency of the spot. |
| `base_forwarding_curve`, `quote_forwarding_curve` | `{"id": ...}` of each index's forwarding curve. Required; other curves of `pricing.rates.curves`, built first, never the curve being bootstrapped. |
| `base_discount_curve`, `quote_discount_curve` | `{"id": ...}` of a leg's discount curve. **Exactly one** is given: it is the collateral currency's discount curve (built first); the leg whose reference is absent is discounted with the curve being bootstrapped. |
| `spread_on_base_leg` | `true`: the basis is on the base-currency leg; `false`: on the quote-currency leg. Required. |
| `payment_frequency` | Coupon frequency of a compounded overnight leg. Required when either index is overnight (and must then equal the IBOR index's tenor if the other leg is IBOR); must be absent when both indices are IBOR, whose legs pay at their index tenor. |
| `payment_lag` | Business days (helper calendar, Following) between each accrual end and its payment, also applied to the final notional exchange. Required; `>= 0`. |
| `calendar`, `business_day_convention`, `end_of_month` | Swap schedule conventions. Required. |
| `mtm_reset` | Required; must be `false` (resetting notionals are not supported in this version, `400`). |

```json
{
  "point_type": "CrossCcyBasisHelper",
  "point": {
    "spread": -0.0017,
    "tenor": {"n": 5, "unit": "Years"},
    "fx_spot": "EURUSD_SPOT",
    "base_index": {"id": "EUR_ESTR"},
    "base_forwarding_curve": {"id": "EUR_ESTR_OIS"},
    "quote_index": {"id": "USD_SOFR"},
    "quote_forwarding_curve": {"id": "USD_SOFR_OIS"},
    "quote_discount_curve": {"id": "USD_SOFR_OIS"},
    "spread_on_base_leg": true,
    "payment_frequency": "Quarterly",
    "payment_lag": 0,
    "calendar": "TARGET",
    "business_day_convention": "ModifiedFollowing",
    "end_of_month": false,
    "mtm_reset": false
  }
}
```

### Which curve is built

The pillar above sits on the EUR curve for USD-collateralised trades: the USD
leg (SOFR, projected and discounted off `USD_SOFR_OIS`) is the collateral
side, the EUR leg (ESTR projected off `EUR_ESTR_OIS`) is discounted with the
curve under construction, and the -17 bp basis is on the EUR leg. Giving
`base_discount_curve` instead and leaving `quote_discount_curve` absent flips
the pair: the same pillars then bootstrap a EUR-collateralised USD discount
curve. In QuantLib's terms, `isFxBaseCurrencyCollateralCurrency` is true when
`base_discount_curve` is the given one, and `isBasisOnFxBaseCurrencyLeg` is
`spread_on_base_leg`.

### Constant notional

Both notionals stay fixed for the life of the swap, so the FX spot rate
cancels from the par condition: changing `rate` on the spot leaves a curve
built from basis pillars alone unchanged (a curve that also carries
`FxSwapHelper` pillars does move through them). The spot is still required:
it fixes which currency is which, and its `spot_days` is the swap's
settlement lag. Resetting-notional swaps (`mtm_reset: true`), where the spot
does matter, are not available yet.

### Legs and indices

An IBOR index pays one fixing per period at its own tenor. An overnight index
(ESTR, SOFR, ...) pays a compounded coupon every `payment_frequency`; QuantLib
needs that frequency explicitly, so it is required as soon as either index is
overnight, and it must equal the IBOR tenor when the legs are mixed (a 3M IBOR
leg against SOFR pays quarterly). With two IBOR indices there is nothing to
choose and the field must be absent. The forwarding curves are always other
curves of the request: QuantLib builds both legs from the indices as given, so
a leg projected off the curve under construction has no forwards to read.
`IndexDef.currency` is checked against the spot's currencies; an index in the
wrong currency is a `400` naming `base_index` / `quote_index`.

### Dependencies, pillar dates and the cache

The three referenced curves are dependencies of the curve carrying the pillar
and are bootstrapped first whatever the order of `pricing.rates.curves`; a
reference to a curve that is not in the request is a `404`, a reference to the
curve being bootstrapped itself is a `400`, a cycle is a `400`. The reported
`pillar_dates` are the helpers' own: settlement `spot_days` business days
after the valuation date on the helper calendar, the schedule end at
settlement + `tenor` adjusted with the helper convention, shifted by the
payment lag (the last payment date is the pillar). The curve's cache entry is
keyed on the spread, every convention, the three curve references (through
their own keys), both index definitions and the spot's full content; a spot
change therefore misses even when the rebuilt curve is identical, while
curves without FX pillars are unaffected by the spot.

Rejected pillars (`400` naming the field): both or neither of `spread` /
`quote_id`; both or neither of `base_discount_curve` / `quote_discount_curve`;
an index whose currency is not the spot's corresponding currency; a missing
`spread_on_base_leg`, `payment_lag` (or a negative one), `calendar`,
`business_day_convention`, `end_of_month` or `mtm_reset`; `mtm_reset: true`;
`payment_frequency` absent with an overnight index, present with two IBOR
indices, not matching the IBOR tenor on mixed legs, or not periodic; a
forwarding or discount curve equal to the curve being bootstrapped. Missing
required strings and tables (`tenor`, `fx_spot`, the indices, the forwarding
curves) are rejected by the JSON parser. An unknown `fx_spot`, `quote_id`,
index or curve is a `404`. `TenorBasisSwapHelper` is the only remaining
schema-ready pillar that returns `501`.

## FX forward

`POST /price-fx-forward` prices outright FX forwards: at `maturity_date` one
party delivers `base_notional` units of the base currency against
`base_notional x forward_rate` units of the quote currency. Each forward names
the FX spot it is priced off (`pricing.fx.spots`, see "FX spot market data")
and one discount curve per currency; nothing is inferred from curve or index
ids. QuantLib has no FX forward instrument: the price is discount-factor
algebra on the two curves, the same algebra `FxSwapRateHelper` uses, so a
forward maturing on an FX swap pillar of a collateral-adjusted curve reprices
that pillar's spot + points as its fair rate.

### Request

```json
{
  "pricing": { "as_of_date": "2025-01-15", "rates": { "...": "curves EUR_USD_COLLATERAL, USD_SOFR_OIS" },
               "fx": { "spots": [ { "id": "EURUSD_SPOT", "base_currency": "EUR", "quote_currency": "USD",
                                    "rate": 1.0850, "spot_days": 2,
                                    "settlement_calendars": ["TARGET", "UnitedStatesSettlement"],
                                    "business_day_convention": "ModifiedFollowing" } ] } },
  "fx_forwards": [
    {
      "fx_forward": {
        "base_currency": "EUR",
        "quote_currency": "USD",
        "base_notional": 10000000.0,
        "forward_rate": 1.0950,
        "maturity_date": "2025-07-17",
        "direction": "BuyBase"
      },
      "fx_spot": "EURUSD_SPOT",
      "base_discounting_curve": "EUR_USD_COLLATERAL",
      "quote_discounting_curve": "USD_SOFR_OIS",
      "reporting_currency": "USD"
    }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `fx_forward.base_currency` | ISO 4217 code (three uppercase letters). One unit of it is exchanged for `forward_rate` units of `quote_currency`. Must equal the spot's `base_currency`. Required. |
| `fx_forward.quote_currency` | ISO 4217 code; must equal the spot's `quote_currency`. A forward quoted the other way round than its spot is rejected, never inverted. Required. |
| `fx_forward.base_notional` | Notional in base-currency units. Presence-required, finite, `> 0`. |
| `fx_forward.forward_rate` | Contract rate, quote units per base unit. Presence-required, finite, `> 0`. |
| `fx_forward.maturity_date` | Delivery date, `YYYY-MM-DD`. Adjusted with the spot's joint settlement calendar and business-day convention (as an FX swap's far date is); the adjusted date must fall after the spot date. Required. |
| `fx_forward.direction` | `BuyBase` or `SellBase` for the party whose NPV is reported. Presence-required. |
| `fx_spot` | Id in `pricing.fx.spots`: the pair, the spot rate, the spot lag and the settlement calendars. Required. |
| `base_discounting_curve` | Curve in `pricing.rates.curves` that discounts the base-currency cash flow (for a collateralised trade, that currency's collateral-adjusted curve). Required. |
| `quote_discounting_curve` | Curve that discounts the quote-currency cash flow. Required. |
| `reporting_currency` | Currency of `npv`: the forward's base or quote currency. Any other value is a `400` (a third reporting currency is not supported). Required. |

### Response

One row per forward, in request order. No field is optional: a reported
`0.0` is a computed zero.

| Field | Currency / unit | Meaning |
| --- | --- | --- |
| `npv` | `reporting_currency` | Present value, positive in favour of the party whose `direction` was given. |
| `fair_forward_rate` | quote per base | The zero-NPV forward rate for the adjusted maturity. |
| `forward_points` | price units of the pair | `fair_forward_rate - spot`, as an FX swap screen quotes them. |
| `base_leg_pv` | base currency | PV of the base-currency cash flow (positive when received). |
| `quote_leg_pv` | quote currency | PV of the quote-currency cash flow (negative when paid). |
| `spot_date` | ISO date | Spot date used: the evaluation date, adjusted on the joint calendar, plus `spot_days` business days. |
| `maturity_date` | ISO date | The maturity after adjustment with the spot's calendar and convention. |
| `fx_spot_used` | quote per base | The spot rate the forward was priced with, inline or through the referenced `Fx` quote. |

### Pricing

With `S` the spot rate (delivery on the spot date `t_s`), `T` the adjusted
maturity, `N` the base notional, `K` the contract rate, `sign = +1` for
`BuyBase` and `-1` for `SellBase`, and `DF_b`, `DF_q` the two discount
curves:

```
base_leg_pv  = sign * N * DF_b(T)                     [base currency]
quote_leg_pv = -sign * N * K * DF_q(T)                [quote currency]
X            = S * DF_q(t_s) / DF_b(t_s)              [as-of exchange rate, quote per base]
npv          = base_leg_pv * X + quote_leg_pv         [reporting_currency = quote]
             = base_leg_pv + quote_leg_pv / X         [reporting_currency = base]
fair_forward_rate = X * DF_b(T) / DF_q(T)
                  = S * [DF_b(T) / DF_b(t_s)] / [DF_q(T) / DF_q(t_s)]
forward_points    = fair_forward_rate - S
```

`X` converts between the two currencies at the valuation date (see "FX spot
market data"): one base unit delivered at `t_s` is worth `DF_b(t_s)` base
units today and `S` quote units at `t_s`, i.e. `S * DF_q(t_s)` quote units
today. Substituting `K = fair_forward_rate` into `npv` gives zero identically,
so repricing a forward at its reported fair rate returns an NPV of zero to
rounding, and `npv_base * X = npv_quote`. Every value is as of the evaluation
date (the curves' reference date), like the NPV of every other product. The
spot is per-request data and never cached; the curves are cached as usual, and
a spot change leaves the pure-rates curves' cache entries untouched.

### Rejected requests

Each is a `400` naming the field: an empty `fx_forwards`; a currency that is
not three uppercase letters; `base_currency` equal to `quote_currency`; a
missing, non-positive or non-finite `base_notional` or `forward_rate`; a
missing `direction`; a `maturity_date` that is not `YYYY-MM-DD` or whose
adjusted date is not after the spot date; a pair that is not the spot's pair
in the same order (`PriceFxForward.fx_spot` is named); a `reporting_currency`
outside the pair. Missing required strings and tables (`fx_forward`,
`maturity_date`, `fx_spot`, the two curve ids, `reporting_currency`) are
rejected by the JSON parser. An unknown `fx_spot` or curve id is a `404`, as
is an unknown spot `quote_id`; a spot `quote_id` that is not an `Fx` quote is
a `400`.

Worked examples, each checked against a QuantLib reference in the gate, are
in `examples/data/fx_forward/`: the EUR/USD 6M buy, its sold twin, the same
reported in EUR, a 1Y forward struck on-market (spot + 1Y points, NPV zero
to bootstrap accuracy), the spot through an `Fx` quote, and a USD/JPY 3M sale
on SOFR and TONA OIS curves.

## Swap legs

Every swap endpoint (`/price-vanilla-swap`, `/price-ois-swap`,
`/price-basis-swap`, `/price-cross-currency-swap`) and the swaption's
underlying use one leg table, `SwapLeg`. Each swap is two legs under
role-named fields (`fixed_leg` / `floating_leg`, `fixed_leg` /
`overnight_leg`, `leg1` / `leg2`); the role fixes which coupon kinds the leg
may carry. The leg is flat, as in the FpML / ORE leg model: the fields every
coupon kind shares (side, currency, notional, schedule, day count, payment
conventions, curves, exchanges) are on the leg, and `coupons` holds only
what is specific to the kind (a fixed rate; an index and a spread; ...).
There is no `swap_type` and no curve id on the request wrapper.

| Field | Meaning |
| --- | --- |
| `pay_receive` | `Pay` or `Receive`: the side of the reported party on this leg's coupons. Presence-required; the two legs of a swap must take opposite values (`400` otherwise). A payer swap is `fixed_leg.pay_receive = "Pay"`. |
| `currency` | ISO 4217 code of the leg (three uppercase letters). A floating leg's index must carry the same `IndexDef.currency`. The two legs of a vanilla, OIS or basis swap must be in one currency, the two legs of a cross-currency swap in two. Required. |
| `notional` | Constant notional of the coupons and of the principal exchanges, `> 0`. Presence-required unless `notionals` is given. |
| `notionals` | Optional per-period notionals, one per coupon period, each `> 0` (amortizing / step-up; the first entry is the exchanged notional). Accepted on the two legs of `/price-vanilla-swap` (with `FixedCoupons` or `IborCoupons`); a `400` naming the endpoint elsewhere. |
| `schedule` | Accrual schedule of the coupons. Required. |
| `day_counter` | Accrual day count. Presence-required with `FixedCoupons`, `IborCoupons`, `CmsCoupons`; accepted but not read with `OvernightCoupons` (the index's day count applies). |
| `payment_convention` | Business-day convention of the payment dates. Presence-required. |
| `payment_calendar` | Calendar the payment dates are adjusted (and lagged) on. Absent = the schedule's calendar. Presence-required on both legs of `/price-ois-swap`; a `400` with `CmsCoupons`. |
| `payment_lag` | Business days between each accrual end and its payment (`>= 0`). Absent = 0. Presence-required on both legs of `/price-ois-swap` (QuantLib's `OvernightIndexedSwap` applies one lag to both legs; here it is a per-leg convention); a `400` with `CmsCoupons`. |
| `coupons_type`, `coupons` | The kind-specific coupon fields, a union written as a tag and a value (the tag first): `FixedCoupons`, `IborCoupons`, `OvernightCoupons` or `CmsCoupons`; which are accepted depends on the leg's role (table below). |
| `discounting_curve` | Curve in `pricing.rates.curves` that discounts every flow of the leg (coupons and exchanges). Required. |
| `forwarding_curve` | Curve the floating index projects off (for `CmsCoupons`, the curve the swap index's IBOR leg projects off). Required with `IborCoupons` / `OvernightCoupons` / `CmsCoupons`, rejected with `FixedCoupons`. |
| `initial_exchange` | Whether the leg's notional is exchanged on its schedule's start date. Presence-required on `/price-cross-currency-swap`; on the single-currency endpoints absent = `false`, and an explicit `true` is priced (the exchange becomes a `NotionalExchange` flow of the leg). Rejected when `true` on a swaption underlying. |
| `final_exchange` | Whether the leg's notional is exchanged on the last coupon's payment date. Same presence rule as `initial_exchange`. |

The coupon tables (kind-specific fields only):

| `coupons_type` | Accepted as | Fields | Index |
| --- | --- | --- | --- |
| `FixedCoupons` | `VanillaSwap.fixed_leg`, `OisSwap.fixed_leg`, either cross-currency leg | `rate` (decimal, may be negative) | none |
| `IborCoupons` | `VanillaSwap.floating_leg`, either `BasisSwap` leg, either cross-currency leg | `index`, `spread`, `fixing_days` (absent = the index's own `fixing_days`; `>= 0`), `in_arrears` (fixes at the accrual end, no convexity adjustment) | an IBOR index; an overnight index is a `400` that names `OvernightCoupons` |
| `OvernightCoupons` | `OisSwap.overnight_leg`, either `BasisSwap` leg, either cross-currency leg | `index`, `spread`, `averaging_method`, `lookback_days`, `lockout_days`, `apply_observation_shift` (presence-required), `telescopic_value_dates` | an overnight index; an IBOR index is a `400` that names `IborCoupons` |
| `CmsCoupons` | `VanillaSwap.floating_leg` only | `swap_index_id`, `swap_tenor`, `swaption_vol_id`, `gear`, `spread`, `fixing_days` (negative = the swap index's spot days), `cap`, `floor`, `pricer` | the swap index's IBOR leg (`pricing.rates.swap_indices`) |

A leg is built once, by one piece of code, whatever endpoint it comes
through: `FixedCoupons` is QuantLib's `FixedRateLeg`, `IborCoupons` its
`IborLeg` with a zero-volatility pricer (the chains `QuantLib::VanillaSwap`
assembles), `OvernightCoupons` its `OvernightLeg` with the OIS payment and
observation conventions (the chain `QuantLib::OvernightIndexedSwap`
assembles), `CmsCoupons` its `CmsLeg` with the requested CMS pricer. Each leg
pays on its own `payment_convention` / `payment_calendar` / `payment_lag`,
prices its own `notional` and is discounted on its own curve.

A leg in JSON:

```json
{
  "pay_receive": "Receive",
  "currency": "EUR",
  "notional": 1000000.0,
  "schedule": { "effective_date": "2025-01-17", "termination_date": "2030-01-17",
                "frequency": "Semiannual", "calendar": "TARGET",
                "convention": "ModifiedFollowing", "termination_date_convention": "ModifiedFollowing",
                "date_generation_rule": "Forward", "end_of_month": false },
  "day_counter": "Actual360",
  "payment_convention": "ModifiedFollowing",
  "coupons_type": "IborCoupons",
  "coupons": { "index": { "id": "EUR_6M" }, "spread": 0.0 },
  "discounting_curve": "EUR_OIS",
  "forwarding_curve": "EUR_6M_FWD"
}
```

### Legs in the response

Every swap row reports `npv` and `legs`, one `SwapLegResult` per leg in
request order, plus the endpoint's fair quantity:

| Field | Meaning |
| --- | --- |
| `npv` | Total present value in the reporting currency (the legs' currency on the single-currency endpoints), positive in favour of the reported party (the one whose `pay_receive` sides were given). |
| `legs[i].npv` | Present value of leg `i` (coupons and exchanges) in its own currency, signed from the reported party's view: the leg's own-frame value (as the receiver of its coupons sees it) times `-1` for a leg the party pays and `+1` for a leg it receives. A paid leg is negative only when it is worth paying for (paying 2.55% fixed on a 3% curve is in the payer's favour and positive). `npv` is the sum of the legs. |
| `legs[i].npv_reporting` | `legs[i].npv` in the reporting currency; equal to `legs[i].npv` on the single-currency endpoints. |
| `legs[i].flows` | With `include_flows`: the leg's future flows in leg order (coupons first, then the exchanges), in the leg's own frame: coupon amounts positive, the initial exchange `-notional`, the final `+notional`. Every flow carries `kind` (`Coupon` or `NotionalExchange`); a `NotionalExchange` has `payment_date`, `amount`, `discount`, `present_value` and `kind` only. The sum of a leg's `present_value`s is its own-frame PV (`legs[i].npv` without the side's sign). An overnight coupon's `rate` is the compounded rate (plus spread) and `index_fixing` the fixing on its first fixing date; a CMS coupon also carries `cms_swap_rate`. Flows on the evaluation date are excluded. |

With `L_i` the flows of leg `i` in its own frame, `D_i` its discounting
curve, `s_i = -1` for `Pay` / `+1` for `Receive` and `B_i = s_i *
CashFlows::bps(coupons of leg i, D_i)` its signed basis-point sensitivity
(exchanges excluded):

```
legs[i].npv = s_i * CashFlows::npv(L_i, D_i)
npv         = legs[0].npv + legs[1].npv                      (one currency)
fair_rate   = rate_fixed   - npv / (B_fixed / 1e-4)          (vanilla, OIS: QuantLib's VanillaSwap / OvernightIndexedSwap fairRate)
fair_spread = spread_float - npv / (B_float / 1e-4)          (vanilla, OIS: the floating / overnight leg; QuantLib's fairSpread)
fair_spread = spread_k     - npv * 1e-4 / B_k                (basis: leg k = the leg carrying the request's spread)
```

Every swap endpoint reports `fair_rate` iff exactly one leg carries
`FixedCoupons` and `fair_spread` iff a leg carries `IborCoupons`,
`OvernightCoupons` or `CmsCoupons` (a fixed-vs-floating swap reports both,
a float/float swap only `fair_spread`, a fixed/fixed cross-currency swap
neither). Each holds the other leg and every exchange fixed; repricing at
the fair value gives an NPV of zero to rounding (a CMS leg with a `cap` /
`floor` keeps its strikes, so there `fair_spread` zeroes the NPV to first
order). A fair quantity is absent when its leg's annuity is zero.

### Rejected requests (every swap endpoint)

Each is a `400` naming the field: a missing `pay_receive`; both legs `Pay`
or both `Receive`; a missing `coupons` / `coupons_type`, or a coupon kind
the leg's role does not accept (the message lists the accepted kinds);
`IborCoupons` on an overnight index (names `OvernightCoupons`) or
`OvernightCoupons` on an IBOR index (names `IborCoupons`); a missing
`forwarding_curve` on a floating leg or a present one on a fixed leg; a
missing, non-positive or non-finite `notional`; a per-period `notionals`
vector outside the vanilla swap; a missing `schedule`, `day_counter` or
`payment_convention`; a missing `payment_calendar` / `payment_lag` on an OIS
leg or a present one on a CMS leg; a non-finite `rate` / `spread`; a
missing overnight convention; negative `fixing_days` / `payment_lag` /
`lookback_days` / `lockout_days`; a currency that is not three uppercase
letters; a leg currency that is not its floating index's `IndexDef.currency`;
two currencies on a single-currency endpoint (use
`/price-cross-currency-swap`) or one currency on the cross-currency
endpoint. Missing required strings and tables (the swap, its legs,
`currency`, `schedule`, `coupons`, `discounting_curve`) are rejected by the
JSON parser. An unknown curve, index, swap index or vol id is a `404`.

## Vanilla swap

`POST /price-vanilla-swap` prices a fixed leg against an IBOR or CMS
floating leg in one currency. `VanillaSwap.fixed_leg` carries
`FixedCoupons`, `VanillaSwap.floating_leg` carries `IborCoupons` or
`CmsCoupons` (a CMS swap is a vanilla swap whose floating leg carries CMS
coupons; the response then adds the `used_cms_*` block with the effective
pricer settings). Both legs accept a per-period `notionals` vector
(amortizing / step-up) in place of the constant `notional`.

```json
{
  "pricing": { "as_of_date": "2025-01-15", "rates": { "...": "indices EUR_6M; curves EUR_OIS, EUR_6M_FWD" } },
  "swaps": [
    {
      "vanilla_swap": {
        "fixed_leg": {
          "pay_receive": "Pay",
          "currency": "EUR",
          "notional": 1000000.0,
          "schedule": { "effective_date": "2025-01-17", "termination_date": "2030-01-17",
                        "frequency": "Annual", "calendar": "TARGET", "...": "..." },
          "day_counter": "Thirty360",
          "payment_convention": "ModifiedFollowing",
          "coupons_type": "FixedCoupons",
          "coupons": { "rate": 0.035 },
          "discounting_curve": "EUR_OIS"
        },
        "floating_leg": {
          "pay_receive": "Receive",
          "currency": "EUR",
          "notional": 1000000.0,
          "schedule": { "frequency": "Semiannual", "...": "..." },
          "day_counter": "Actual360",
          "payment_convention": "ModifiedFollowing",
          "coupons_type": "IborCoupons",
          "coupons": { "index": { "id": "EUR_6M" }, "spread": 0.0 },
          "discounting_curve": "EUR_OIS",
          "forwarding_curve": "EUR_6M_FWD"
        }
      }
    }
  ],
  "include_flows": false
}
```

Response row: `npv`, `fair_rate` (the fixed rate that zeroes `npv`, the
floating leg held fixed; also for a CMS floating leg), `fair_spread` (the
floating leg's spread that zeroes `npv`, the fixed leg held fixed; also for
a CMS floating leg), `legs[0]` (the fixed leg), `legs[1]` (the floating leg)
and, for a CMS floating leg,
`used_cms_pricer_type`, `used_cms_yield_curve_model`,
`used_cms_mean_reversion` and the `used_cms_hagan_*` limits. Worked
examples: `examples/data/ir_swaps/irs_*.json` and `cms_*.json`.

The CMS pricer reads the swaption vol `coupons.swaption_vol_id` of any kind.
A `SpreadFromATM` smile cube or a SABR surface (`SwaptionSabrParamsSpec`,
`SwaptionSabrCalibrateSpec`) is built on the ATM forwards of its own
`swap_index_id`, computed on the CMS leg's `discounting_curve` and
`forwarding_curve`, as `/price-swaption` computes them on the trade's curves.

## OIS swap

`POST /price-ois-swap` prices a fixed leg against a compounded (or
averaged) overnight leg in one currency. `OisSwap.fixed_leg` carries
`FixedCoupons`, `OisSwap.overnight_leg` carries `OvernightCoupons`. Both legs
state `payment_calendar` and `payment_lag` (presence-required on this
endpoint: an OIS pays with the overnight calendar and lag): an OIS that pays
two business days after each period end states
`"payment_calendar": "TARGET", "payment_lag": 2` on both legs, a plain one
`"payment_lag": 0`.

Response row: `npv`, `fair_rate` (the fixed rate that zeroes `npv`),
`fair_spread` (the overnight leg's spread that zeroes `npv`), `legs[0]` (the
fixed leg), `legs[1]` (the overnight leg). Worked examples:
`examples/data/ir_swaps/ois_*.json`.

## Basis swap

`POST /price-basis-swap` prices two floating legs in one currency, each
`IborCoupons` or `OvernightCoupons` (3M vs 6M IBOR, IBOR vs overnight),
each projected on its own `forwarding_curve` and discounted on its own
`discounting_curve`.

Response row: `npv`, `fair_spread` and `legs[0]` / `legs[1]` (`leg1` /
`leg2`). `fair_spread` is the par spread of the leg that carries the
request's spread: `leg1` when only `leg1.coupons.spread` is non-zero,
`leg2` otherwise (both spreads zero or both non-zero: `leg2`, the quoted
leg by market convention), the other leg held fixed. Worked examples:
`examples/data/ir_swaps/basis_*.json`.

## Swaption underlying

`POST /price-swaption` takes its underlying as a `VanillaSwap` or an
`OisSwap` in the same leg shape (`"underlying_type": "VanillaSwap"` before
`"underlying"`). The swaption's curves are the underlying legs': both legs
must name the same `discounting_curve` (the swaption is priced on one
discount curve, `400` otherwise) and the floating / overnight leg's
`forwarding_curve` projects the index (on a `HullWhiteLattice` model, see
"Hull-White engines and the forwarding curve" for the engine this
selects); the request wrapper keeps only the
swaption-specific references (`volatility`, `model`). The underlying is
priced from QuantLib's own `VanillaSwap` / `OvernightIndexedSwap` built from
the two legs, which takes the fixed leg's notional for both legs, adjusts
both legs' payments with the floating schedule's convention and fixes the
IBOR leg on the index's own fixing days; `fixed_leg.pay_receive = "Pay"` is
a payer swaption. On an underlying leg `CmsCoupons`, `in_arrears`, a
per-period `notionals` vector and a `true` exchange flag are each a `400`
naming the field.

## Cross-currency swap

`POST /price-cross-currency-swap` prices swaps with two legs in two
currencies. Each leg is a `SwapLeg` (see "Swap legs"): a coupon stream
(fixed, IBOR or compounded overnight; `CmsCoupons` is a `400` on this
endpoint) in one currency, paid or received by the reported party,
discounted on its own curve, with its own principal exchanges, both
presence-required here. The swap names the FX spot that converts between the two currencies
(`pricing.fx.spots`, see "FX spot market data") and the currency its total
NPV is reported in. QuantLib has no cross-currency swap instrument: each leg
is a QuantLib cash-flow leg (coupons plus `SimpleCashFlow` exchanges) valued
with `CashFlows::npv` / `CashFlows::bps`; the conversion uses the same as-of
exchange rate as the FX forward, so a basis swap with the conventions of a
`CrossCcyBasisHelper` pillar reprices that pillar's spread as its fair
spread.

### Request

```json
{
  "pricing": { "as_of_date": "2025-01-15",
               "rates": { "...": "indices EUR_ESTR, USD_SOFR; curves EUR_USD_COLLATERAL, EUR_ESTR_OIS, USD_SOFR_OIS" },
               "fx": { "spots": [ { "id": "EURUSD_SPOT", "base_currency": "EUR", "quote_currency": "USD",
                                    "rate": 1.0850, "spot_days": 2,
                                    "settlement_calendars": ["TARGET", "UnitedStatesSettlement"],
                                    "business_day_convention": "ModifiedFollowing" } ] } },
  "swaps": [
    {
      "cross_currency_swap": {
        "leg1": {
          "pay_receive": "Pay",
          "currency": "EUR",
          "notional": 10000000.0,
          "schedule": { "effective_date": "2025-01-17", "termination_date": "2030-01-17",
                        "frequency": "Annual", "calendar": "TARGET", "...": "..." },
          "day_counter": "Thirty360",
          "payment_convention": "ModifiedFollowing",
          "coupons_type": "FixedCoupons",
          "coupons": { "rate": 0.0255 },
          "discounting_curve": "EUR_USD_COLLATERAL",
          "initial_exchange": true,
          "final_exchange": true
        },
        "leg2": {
          "pay_receive": "Receive",
          "currency": "USD",
          "notional": 10850000.0,
          "schedule": { "frequency": "Quarterly", "...": "..." },
          "payment_convention": "ModifiedFollowing",
          "payment_calendar": "TARGET",
          "payment_lag": 0,
          "coupons_type": "OvernightCoupons",
          "coupons": { "index": { "id": "USD_SOFR" }, "spread": 0.0, "averaging_method": "Compound",
                       "lookback_days": 0, "lockout_days": 0, "apply_observation_shift": false },
          "discounting_curve": "USD_SOFR_OIS",
          "forwarding_curve": "USD_SOFR_OIS",
          "initial_exchange": true,
          "final_exchange": true
        }
      },
      "fx_spot": "EURUSD_SPOT",
      "reporting_currency": "USD"
    }
  ],
  "include_flows": false
}
```

| Field | Meaning |
| --- | --- |
| `cross_currency_swap.leg1`, `leg2` | The two `SwapLeg`s, in different currencies (the same currency on both is a `400`: that is a vanilla, OIS or basis swap). Required. Reported as `legs[0]` and `legs[1]`. |
| `fx_spot` | Id in `pricing.fx.spots`. Its base and quote currencies must be the two leg currencies, in either order (either leg may be the base-currency leg; the spot is never inverted). Required. |
| `reporting_currency` | Currency of `npv`: `leg1.currency` or `leg2.currency`. Any other value is a `400` (a third reporting currency is not supported). Required. |
| `include_flows` | When true each row lists both legs' future flows (coupons and notional exchanges). Default false. |

### Principal exchanges and signs

The exchanges follow the leg: the party that **receives the leg's coupons
pays the leg's notional on the schedule's start date** (initial exchange)
**and receives it with the last coupon** (final exchange). In the leg's own
frame the flows are therefore coupons `+`, initial exchange `-notional`,
final exchange `+notional`. `pay_receive` then applies the side: the payer
of a leg's coupons receives its initial exchange and pays the final one. A
market-standard EUR/USD swap with `notional_USD = notional_EUR x spot` and
both exchanges on both legs therefore exchanges equal values on the start
date and re-exchanges the same amounts at maturity.

### Response

One row per swap, in request order.

| Field | Currency / unit | Meaning |
| --- | --- | --- |
| `npv` | `reporting_currency` | Total present value, positive in favour of the reported party (the one whose `pay_receive` sides were given). |
| `legs[i].npv` | the leg's currency | Present value of the leg (coupons and exchanges), signed from the reported party's view: the leg's own-frame value (as the receiver of its coupons sees it) times `-1` for a leg the party pays and `+1` for a leg it receives. A paid leg is negative only when it is worth paying for (paying 2.55% fixed with both exchanges on a 3% curve is in the payer's favour and positive). `legs[0]` is `leg1`, `legs[1]` is `leg2`. |
| `legs[i].npv_reporting` | `reporting_currency` | The leg NPV converted at the as-of exchange rate (unchanged for the leg already in the reporting currency); `npv` is their sum. |
| `fair_rate` | rate (decimal) | Present iff exactly one leg has `FixedCoupons`: the fixed rate that zeroes `npv`, holding the other leg and every exchange fixed. Absent for float/float and fixed/fixed swaps. |
| `fair_spread` | rate (decimal) | Present iff a leg has `IborCoupons` or `OvernightCoupons`: the spread on the floating leg of a fixed/float swap, or on **`legs[1]`** (`leg2`) of a float/float one, that zeroes `npv`, holding the other leg and every exchange fixed. Absent for fixed/fixed swaps. |
| `fx_spot_used` | quote per base of the spot | The spot rate used, inline or through the referenced `Fx` quote. |
| `fx_as_of_rate` | quote per base of the spot | `X = S x DF_quote(t_s) / DF_base(t_s)` on the two legs' discounting curves (see "FX forward"). |
| `spot_date` | ISO date | Spot date of the referenced spot. |
| `legs[i].flows` | — | With `include_flows`: the leg's future flows in leg order (coupons first, then the exchanges), in the leg's own frame: coupon amounts positive, the initial exchange `-notional`, the final `+notional`. Every flow carries `kind` (`Coupon` or `NotionalExchange`); a `NotionalExchange` has `payment_date`, `amount`, `discount`, `present_value` and `kind` only. The sum of a leg's `present_value`s is its own-frame PV (`legs[i].npv` without the side's sign). For an overnight coupon `rate` is the compounded rate (plus spread) and `index_fixing` the fixing on the coupon's first fixing date, as on the OIS endpoint. |

### Pricing

For leg `i` with coupon leg `C_i`, notional `N_i` and discounting curve
`D_i`, `s_i = -1` for `Pay` / `+1` for `Receive`, `S` the spot (delivery on
the spot date `t_s`) and `DF_base` / `DF_quote` the discounting curves of the
legs in the spot's base / quote currency:

```
L_i                   = C_i + [initial_exchange] (-N_i at the schedule start)
                            + [final_exchange]   (+N_i on the last coupon's payment date)
legs[i].npv           = s_i * CashFlows::npv(L_i, D_i)              [currency i]
X                     = S * DF_quote(t_s) / DF_base(t_s)            [quote per base, as of today]
legs[i].npv_reporting = legs[i].npv  (x X when converting base -> quote, / X the other way)
npv                   = legs[0].npv_reporting + legs[1].npv_reporting
A_i                   = CashFlows::bps(C_i, D_i) / 1e-4             [annuity of the coupons; exchanges excluded]
fair_rate             = rate_f   - NPV[in the fixed leg's currency] / (s_f * A_f)
fair_spread           = spread_k - NPV[in leg k's currency]         / (s_k * A_k)   (k = the floating leg, legs[1] when both float)
```

The NPV is linear in the fixed rate and in the spread (a fixed coupon is
`N x rate x accrual`; an IBOR or compounded overnight coupon adds the spread
to its rate), so repricing at the reported fair value gives an NPV of zero
to rounding; these are QuantLib's own `VanillaSwap` / `OvernightIndexedSwap`
fair-value formulas. Flows on the evaluation date are excluded, as for every
other swap. The spot is per-request data and never cached; the curves are
cached as usual.

### Rejected requests

Each is a `400` naming the field: an empty `swaps`; a missing `pay_receive`;
both legs `Pay` or both `Receive`; a missing `coupons` / `coupons_type`;
`CmsCoupons`; `IborCoupons` on an overnight index (names `OvernightCoupons`)
or `OvernightCoupons` on an IBOR index (names `IborCoupons`); a missing
`initial_exchange` or `final_exchange`; a missing `forwarding_curve` on a
floating leg or a present one on a fixed leg; a missing, non-positive or
non-finite `notional`; a per-period `notionals` vector; a non-finite `rate`
/ `spread`; a missing `schedule`, `day_counter` (fixed / IBOR legs) or
`payment_convention`; a missing overnight convention (`averaging_method`,
`lookback_days`, `lockout_days`, `apply_observation_shift`); negative
`fixing_days` / `payment_lag` /
`lookback_days` / `lockout_days`; a currency that is not three uppercase
letters; the two legs in the same currency (a vanilla, OIS or basis swap:
use those endpoints); a leg currency that is not its floating index's
`IndexDef.currency`; a spot that does not quote the two leg currencies
(`PriceCrossCurrencySwap.fx_spot` is named); a `reporting_currency` outside
the two legs. Missing required strings and tables (`cross_currency_swap`,
`leg1`, `leg2`, `currency`, `coupons`, `discounting_curve`, `fx_spot`,
`reporting_currency`) are rejected by the JSON parser. An unknown `fx_spot`,
curve or index id is a `404`.

Worked examples, each checked against a QuantLib reference in the gate, are
in `examples/data/cross_currency_swap/`: EUR 2.55% fixed vs USD SOFR with
both exchanges reported in USD and in EUR, the same struck at its fair rate
(NPV zero), USD SOFR vs EUR ESTR - 15 bp with both exchanges (fair spread =
the collateral curve's 5Y basis pillar) and with the final exchange only,
and USD 4.10% fixed vs EUR Euribor 3M received, reported in EUR.

## Commodity swaps

The endpoint prices commodity swaps with two legs, one paid and one
received. Each leg is a fixed price, or the average over each period's
pricing days of a futures contract (a chosen nearby month, rolled before its
last trading date) or of a spot price (a published price with forward prices
by date), plus a spread. The prices are supplied by the caller; a futures
contract whose months are only partly quoted can be completed first with
`/build-commodity-curves` (next section). The discounting curve is an
ordinary `pricing.rates.curves` curve.

### Market data: `pricing.commodity`

```json
"commodity": {
  "contracts": [
    { "id": "SYN_CL", "pricing_calendar": "WeekendsOnly",
      "pricing_holidays": ["2026-11-26", "2026-12-25"],
      "months": [ { "month": "2026-12", "last_trade_date": "2026-11-20", "price": 60.0 },
                  { "month": "2027-01", "last_trade_date": "2026-12-21", "price": 60.4 } ],
      "fixings": [ { "month": "2026-12", "date": "2026-11-12", "value": 60.0 } ] } ],
  "spot_prices": [
    { "id": "SYN_SPOT", "pricing_calendar": "WeekendsOnly", "pricing_holidays": ["2026-11-26"],
      "interpolation": "Linear", "extrapolate_flat": true,
      "points": [ { "date": "2026-11-15", "price": 59.5 }, { "date": "2026-12-15", "price": 59.75 } ],
      "fixings": [ { "date": "2026-11-12", "value": 59.8 } ] } ]
}
```

| Field | Meaning |
| --- | --- |
| `contracts[].id` | Id a futures leg references (`contract_id`). Unique (a duplicate is a `400`). |
| `contracts[].pricing_calendar` | Calendar of the contract's pricing days (the days it settles). `pricing.calendar_overrides` apply to it. Presence-required. |
| `contracts[].pricing_holidays` | Dates that are not pricing days of this contract, on top of the calendar and its overrides. They change nothing else in the request, so two contracts on the same named calendar can have different exchange holidays. Optional. |
| `contracts[].months` | The delivery months in ascending order: `month` (`YYYY-MM`, the delivery month), `last_trade_date` (ascending too) and `price`, today's price of that month. A price is needed only for a month read on or after the valuation date. `nearby` counts through this list, so a month left out makes the next one the nearby month. Required, non-empty. |
| `contracts[].fixings` | Past settlements: `month`, `date`, `value` (presence-required). One per month and date. |
| `spot_prices[].id` | Id a spot leg references (`spot_id`). Unique. |
| `spot_prices[].pricing_calendar`, `pricing_holidays` | As for a contract: the days the price is published. |
| `spot_prices[].interpolation` | How the forward prices are read between their dates: `Linear` (straight line in calendar days), `BackwardFlat` (a day reads the next point on or after it), `ForwardFlat` (a day reads the last point on or before it). On a point's date every rule reads that point. `LogLinear` and `LogCubic` are a `400`: prices can be zero or negative. Presence-required. |
| `spot_prices[].extrapolate_flat` | When `true`, a day before the first point reads the first price and a day after the last point the last price. When `false` (the default), such a day is a `400`. |
| `spot_prices[].points` | Forward prices by date (`date`, `price`), ascending dates. Required, non-empty. |
| `spot_prices[].fixings` | Past published prices: `date`, `value` (presence-required). One per date. |
| `curve_builds[]` | Contracts and spot prices built in the request from quotes: the entries `curves[]` of `/build-commodity-curves` takes (same fields, same rules, below "Commodity curves from futures quotes"; `include_details` is not read). Each is built after `rates.curves` and registered under its id next to `contracts` and `spot_prices`; a basis entry's base is another entry of this list. An id given twice (two builds of one kind, or a build and a finished entry) is a `400`. The built prices are those `/build-commodity-curves` returns (pasting its response gives the same NPVs, up to the 12 printed decimals of the pasted prices). Builds go through the curve cache when it is enabled. Optional. |

There are no units and no currency anywhere in the request. A quantity is in
the unit the price is quoted in (barrels for a price per barrel), and an
amount is in the currency of the prices supplied; the caller chooses the
`discounting_curve` that matches that currency.

### The swap

```json
"swaps": [ { "commodity_swap": { "leg1": { ... }, "leg2": { ... }, "common_pricing": false } } ],
"include_flows": true,
"include_observations": false
```

`common_pricing` (default `false`): with two floating legs, a day is a
pricing day of a period of either leg only when it is a pricing day of both
legs' contracts or spot prices (each one's calendar, overrides and own
`pricing_holidays`); the observations then list the common days only. A
period not yet paid without a common day is a `400`. `true` on a swap with
a fixed leg, or with a leg reading one price per period, is a `400`.
Without it each leg averages over its own pricing days, as the independent
reference values of the tests do (`ff_*` cases). Common pricing has no
counterpart there; one cross-check: two legs on two exchange calendars
with `common_pricing` give the value of both legs priced on the joint
calendar of the two exchanges (a day common to both).

| Leg field | Meaning |
| --- | --- |
| `pay_receive` | `Pay` or `Receive`. The two legs must be opposite. Presence-required. |
| `periods` | The calculation periods, generated or explicit (below). Required. |
| `quantity` | `value` (one quantity for every period) or `values` (one per period, as many as there are periods), and `basis`: `PerPeriod` (the quantity of the whole period) or `PerPricingDay` (the quantity of each pricing day, so the period's quantity is the value times its number of pricing days). Quantities are finite and `>= 0`. `basis` is presence-required. |
| `price_type` / `price` | `CommodityFixedPrice` with `price` (every period) or `prices` (one per period); `FuturesFloatingPrice` with `contract_id`, `nearby` (`1` = front month, `2` = the next one; presence-required, `>= 1`), `roll_days_before_expiry` (presence-required, `>= 0`), `spread` (default 0) and `observation` (`DailyAverage`, the default, or `OnePricePerPeriod`, below); `SpotFloatingPrice` with `spot_id` and `spread` (default 0). The spread is added to each period's average, in price units. |
| `payment_calendar`, `payment_lag`, `payment_convention` | The payment date: `payment_lag` business days of `payment_calendar` after the period's last day, adjusted with `payment_convention` (`payment_calendar.advance(last day, payment_lag days, payment_convention)`). Presence-required; `payment_lag >= 0`. |
| `discounting_curve` | Id of a `pricing.rates.curves` curve; every payment of the leg is discounted on it. Required. |

`include_flows` lists every leg's flows; `include_observations` lists, in
every floating flow, one observation per pricing day. `include_observations`
without `include_flows` is a `400`.

**Periods.** Both days of a period are included. Exactly one of two forms is
given:

- *generated*: `start_date`, `end_date` and `frequency`. `Monthly`,
  `Quarterly`, `Semiannual` and `Annual` give calendar months, quarters
  (January to March, April to June, ...), half-years (January to June, July
  to December) and years, the first one cut to start on `start_date` and the
  last one cut to end on `end_date`. `Once` gives one period from
  `start_date` to `end_date`. Any other frequency is a `400`. Example:
  `2026-11-15` to `2027-03-31` `Monthly` gives 15 to 30 November, December,
  January, February and March.
- *explicit*: `periods`, a list of `{start_date, end_date}` in ascending
  order. They must not overlap; gaps between them are allowed.

Period dates are never moved for weekends or holidays: the pricing days are
the days inside the period that are pricing days of the leg's contract or
spot price. A floating period not yet paid without a pricing day is a
`400`.

A fixed leg with `PerPricingDay` has no calendar of its own: it counts the
pricing days of the floating leg's period with the same first and last day.
Against another fixed leg it is a `400`, and so is a period not yet paid
without such a floating period.

**Which futures month is read.** On each pricing day the front month is the
first listed month that is still read on that day: a month is read up to
and including the pricing day `roll_days_before_expiry` pricing days before
its last trading date (with `0`, up to and including the last trading date
itself). `nearby` then counts on from the front month through the listed
months. Worked example with the December month last traded on Friday 20
November and the January month after it:

| Pricing day | roll 0, nearby 1 | roll 2, nearby 1 | roll 0, nearby 2 |
| --- | --- | --- | --- |
| Wed 18 Nov | 2026-12 | 2026-12 | 2027-01 |
| Thu 19 Nov | 2026-12 | 2027-01 | 2027-01 |
| Fri 20 Nov | 2026-12 | 2027-01 | 2027-01 |
| Mon 23 Nov | 2027-01 | 2027-01 | 2027-02 |

The pricing days counted back are the contract's (its calendar, the
overrides and its own `pricing_holidays`). A day that needs a month after
the last listed one is a `400`.

**Fixings and the valuation date.** A pricing day before the valuation date
reads its fixing: the contract's settlement of the month read on that day,
or the spot price's published price. A missing fixing is a `400` naming the
day (and the month). On the valuation date the fixing is used when given,
otherwise today's price. After it, a futures day reads the month's `price`
(a month without one is a `400`) and a spot day the forward price
interpolated on the points.

**One price per period** (`observation: OnePricePerPeriod` on a futures
leg): for a contract whose settlement price is itself a period average (a
calendar-month average contract). Each period reads ONE price: the
contract month of the period's last day (`YYYY-MM` of `end_date`), on the
earlier of the payment date and that month's last trading date, moved back
to a pricing day of the contract when it is not one. Before the valuation
date that day reads the month's fixing on it (a missing fixing is a `400`);
on it, the fixing when given; after it, the month's `price`. A quarter paid
once reads only its last month; a period partly in the past reads the
contract as quoted (no realised days). The flow has one observation
(`pricing_days` 1) and the delta goes to that month. `nearby` and
`roll_days_before_expiry` are a `400` in this mode, so is a quantity
`PerPricingDay` on either leg, and a period whose month the contract does
not list. Not in this mode: reading the month of the period's start, a
month offset, or a balance-of-the-month average of daily fixings and the
contract price.

**Flows already paid.** A period whose payment date is on or before the
valuation date is not valued: it has no flow and none of its prices are
read (its fixings are not needed). It still counts for `values` and
`prices`, which give one entry for every period.

### Response

One row per swap, in request order. Per period of a leg, with `s = -1` for
`Pay` and `+1` for `Receive`:

```
average       = mean of the prices of the period's pricing days   (floating legs)
price         = the fixed price, or average + spread
quantity      = value (PerPeriod) or value x pricing days (PerPricingDay)
amount        = s x quantity x price
present_value = amount x DF(payment date)
legs[i].npv   = sum of the leg's present values
npv           = legs[0].npv + legs[1].npv
```

Each leg averages over its own pricing days; the average is arithmetic,
with every pricing day weighted equally.

| Field | Meaning |
| --- | --- |
| `npv` | Total present value, in the currency of the prices supplied, positive in favour of the party whose `pay_receive` sides were given. |
| `fair_fixed_price` | Fixed leg against a floating leg only: the single fixed price, the same for every period, that zeroes `npv` with the floating leg unchanged: `-npv(floating leg) / (s_fixed x sum of quantity x DF)` over the fixed leg's flows. Absent otherwise. |
| `fair_spread` | Floating leg against a floating leg only: the spread on `leg2` that zeroes `npv`: `spread_2 - npv / (s_2 x sum of quantity x DF)` over `leg2`'s flows. Absent otherwise. |
| `legs[i].npv` | Signed present value of the leg. `legs[0]` is `leg1`. |
| `legs[i].flows[]` | With `include_flows`: one flow per period not yet paid, in period order: `start_date`, `end_date`, `payment_date`, `pricing_days`, `realised_days` (pricing days read from a fixing), `quantity` (after the basis), `amount`, `discount`, `present_value`. A floating flow adds `average` (before the spread), `realised_average` (of the fixing days; absent when there are none), `expected_average` (of the days read from today's prices; absent when there are none) and `spread`. A fixed flow adds `price`; its `pricing_days` is the count used by `PerPricingDay` (0 with `PerPeriod`). |
| `flows[].observations[]` | With `include_observations`, on floating flows: one per pricing day, `date`, `contract_month` (futures only), `price` and `source` (`Fixing` or `Curve`, a price read from today's market data). |
| `deltas[]` | Always present: the change of `npv` per unit change of each input price read from today's market data, discounted (an amount in the currency of the prices, today). Futures prices are named by `contract_id` and `month`, spot forward prices by `spot_id` and the point's `date`; futures come first, in contract and month order, then spot points in id and date order. Fixings carry no delta. With `Linear`, a day between two points moves both of them by its weights. |
| `quote_deltas[]` | Only when `pricing.commodity.curve_builds` is given: the change of `npv` per unit change of each input of each built entry the swap reads, `curve_id` (the entry) and `month` or `date` (a direct price or basis quote) or `average_quote` (an index), with `delta`. It is `deltas` times the built prices' sensitivities to the inputs (the build's exact solve; filled months through the fill's derivative, by central differences on the fill; inputs of a base through the base, by central differences of the rebuilt chain), summed over every built price. Ordered by entry, then the entry's direct prices in month or date order, then its average quotes. |
| `curve_builds[]` (response root) | Only with `pricing.commodity.curve_builds`: per entry, in request order, `id`, `status` (`Unique` or `Underdetermined`), `max_repricing_difference` and `max_sensitivity` (the largest absolute sensitivity of a live month or point to an input, bases' inputs included). The full report is `/build-commodity-curves`'s. |

For a futures month, `delta = sum over the days reading it of s x quantity
/ pricing days x DF(payment date)`, summed over both legs: the npv is linear
in the input prices, so the delta is exact, and repricing with a price moved
by `h` moves `npv` by `delta x h`.

### Limits

- No units and no currency on the request: quantities are in the unit of the
  price and the discounting curve decides the currency. There is no unit
  conversion and no FX averaging.
- The prices are supplied by the caller, or built from quotes (futures
  prices, average-price quotes, basis quotes) in `pricing.commodity.curve_builds`
  or by `/build-commodity-curves`.
- Each floating leg averages over its own pricing days unless
  `common_pricing`, arithmetically, with no rounding of the average (no
  netting of two floating legs into one rounded price).
- Contract months and last trading dates are listed by the caller; there
  are no expiry rules and no shipped exchange holiday tables
  (`pricing_holidays` carries them).
- Flows paid on or before the valuation date are not valued.

### Rejected requests

Each is a `400` naming the swap (`swaps[1].commodity_swap...`) and the
field or the day: an empty `swaps`;
`include_observations` without `include_flows`; both legs `Pay` or both
`Receive`; a missing `pay_receive`, `payment_calendar`, `payment_lag`,
`payment_convention`, `quantity.basis`, `nearby` or
`roll_days_before_expiry`; both period forms, neither, or a generated form
missing `start_date`, `end_date` or `frequency`; a frequency other than
`Monthly`, `Quarterly`, `Semiannual`, `Annual` or `Once`; a period ending
before it starts; explicit periods that overlap or are not ascending; both
or neither of `value` / `values` or of `price` / `prices`; a `values` or
`prices` count other than the number of periods; a negative or non-finite
quantity; a non-finite price or spread; a negative `payment_lag`; `nearby`
below 1; a negative `roll_days_before_expiry`; a floating period with no
pricing day (periods not yet paid); a fixed leg with `PerPricingDay` and no
floating period with the same dates (periods not yet paid); a pricing day
that needs a month after the last listed one; a month read on or after
the valuation date without a `price`; a missing fixing for a pricing day
before the valuation date; a spot day outside the points with
`extrapolate_flat` false; `common_pricing` with a fixed leg or no common
day; `nearby`, `roll_days_before_expiry` or `PerPricingDay` with one price
per period, or a month the contract does not list; a `LogLinear` or
`LogCubic` spot interpolation;
a missing `pricing_calendar`; months or last trading dates not ascending;
spot points not ascending; two fixings for the same day (and
month); a fixing without `value`; a duplicate contract or spot id. An
unknown `contract_id`, `spot_id` or `discounting_curve` is a `404` naming
the swap and the field (`swaps[1].commodity_swap.leg2.price.contract_id:
commodity contract not found: ...`). Results that overflow (an amount, NPV,
fair value or delta that is not finite) are a `400`.

Every such `400` and `404` carries `details` (the gateway's own errors,
malformed JSON and unknown enum names, do not): `reason`, `swap` (the
index), `path` (the field; for a refusal about the data read, the period:
`swaps[0].commodity_swap.leg2.periods[3]`), and when they apply `date`,
`month`, `contract_id`, `spot_id`. Reasons: `MissingFixing`,
`MonthWithoutPrice`, `MonthNotListed`, `DateOutsidePoints`,
`NoPricingDay`, `NoCommonPricingDay`, `UnknownContract`, `UnknownSpotPrice`,
`UnknownDiscountingCurve`, `NotFinite`, `InvalidInput`. A refusal about the
data read names the period first:
`swaps[0].commodity_swap.leg2.periods[0] (2026-11-01 to 2026-11-30):
commodity contract 'SYN_CL': no fixing of 2026-12 on pricing day 2026-11-05
(before the valuation date)`. An error in `pricing.commodity.contracts` or
`spot_prices` names the field plainly
(`pricing.commodity.contracts[0].months[3].last_trade_date ...`) with
InvalidInput details (`path`); an error in `pricing.commodity.curve_builds`
is the curve build's, with `pricing.commodity.curve_builds[i]` in place of
`curves[i]`.

### A complete request and its response

Synthetic data: two monthly periods, 10,000 per month, 60.50 paid fixed
against the front futures month, valued on 13 November 2026 (before any
pricing day), three discount factors
(`examples/data/commodity_swap/synthetic_two_month_fixed_vs_front_month.json`).

```json
{
  "pricing": {
    "as_of_date": "2026-11-13",
    "rates": { "curves": [ {
      "id": "USD_OIS", "reference_date": "2026-11-13", "day_counter": "Actual365Fixed",
      "interpolator": "LogLinear", "bootstrap_trait": "InterpolatedDiscount",
      "points": [
          {"point_type": "DiscountFactorPoint", "point": {"date": "2026-11-13", "discount_factor": 1.0}},
          {"point_type": "DiscountFactorPoint", "point": {"date": "2027-02-13", "discount_factor": 0.99}},
          {"point_type": "DiscountFactorPoint", "point": {"date": "2027-05-13", "discount_factor": 0.98}} ] } ] },
    "commodity": { "contracts": [ {
      "id": "SYN_CL", "pricing_calendar": "WeekendsOnly",
      "pricing_holidays": ["2026-12-25", "2027-01-01", "2027-01-18"],
      "months": [
          {"month": "2027-01", "last_trade_date": "2026-12-21", "price": 60.0},
          {"month": "2027-02", "last_trade_date": "2027-01-20", "price": 61.0},
          {"month": "2027-03", "last_trade_date": "2027-02-22", "price": 62.0} ] } ] }
  },
  "swaps": [ { "commodity_swap": {
      "leg1": {
        "pay_receive": "Pay",
        "periods": {"start_date": "2026-12-01", "end_date": "2027-01-31", "frequency": "Monthly"},
        "quantity": {"value": 10000.0, "basis": "PerPeriod"},
        "price_type": "CommodityFixedPrice",
        "price": {"price": 60.5},
        "payment_calendar": "UnitedStatesSettlement",
        "payment_lag": 5,
        "payment_convention": "Following",
        "discounting_curve": "USD_OIS" },
      "leg2": {
        "pay_receive": "Receive",
        "periods": {"start_date": "2026-12-01", "end_date": "2027-01-31", "frequency": "Monthly"},
        "quantity": {"value": 10000.0, "basis": "PerPeriod"},
        "price_type": "FuturesFloatingPrice",
        "price": {"contract_id": "SYN_CL", "nearby": 1, "roll_days_before_expiry": 0, "spread": 0.0},
        "payment_calendar": "UnitedStatesSettlement",
        "payment_lag": 5,
        "payment_convention": "Following",
        "discounting_curve": "USD_OIS" } } } ],
  "include_flows": true,
  "include_observations": false
}
```

Response:

```json
{
  "swaps": [ {
    "npv": 6797.792438447243,
    "fair_fixed_price": 60.84249831865,
    "legs": [
      { "npv": -1200783.8290919738,
        "flows": [
          {"start_date": "2026-12-01", "end_date": "2026-12-31", "payment_date": "2027-01-08", "pricing_days": 0, "realised_days": 0, "price": 60.5, "quantity": 10000.0, "amount": -605000.0, "discount": 0.993901078652, "present_value": -601310.1525842748},
          {"start_date": "2027-01-01", "end_date": "2027-01-31", "payment_date": "2027-02-05", "pricing_days": 0, "realised_days": 0, "price": 60.5, "quantity": 10000.0, "amount": -605000.0, "discount": 0.990865581004, "present_value": -599473.6765076991} ] },
      { "npv": 1207581.621530421,
        "flows": [
          {"start_date": "2026-12-01", "end_date": "2026-12-31", "payment_date": "2027-01-08", "pricing_days": 22, "realised_days": 0, "average": 60.318181818182, "expected_average": 60.318181818182, "spread": 0.0, "quantity": 10000.0, "amount": 603181.8181818182, "discount": 0.993901078652, "present_value": 599503.059713999},
          {"start_date": "2027-01-01", "end_date": "2027-01-31", "payment_date": "2027-02-05", "pricing_days": 19, "realised_days": 0, "average": 61.368421052632, "expected_average": 61.368421052632, "spread": 0.0, "quantity": 10000.0, "amount": 613684.2105263158, "discount": 0.990865581004, "present_value": 608078.5618164222} ] } ],
    "deltas": [
        {"contract_id": "SYN_CL", "month": "2027-01", "delta": 6776.598263534275},
        {"contract_id": "SYN_CL", "month": "2027-02", "delta": 9420.51092932663},
        {"contract_id": "SYN_CL", "month": "2027-03", "delta": 3650.557403700647} ] } ]
}
```

December reads the January month up to its last trading date (21
December, 15 pricing days at 60.00) and the February month after it (7 days
at 61.00); 25 December is one of the contract's own holidays. January
reads the February month to 20 January and the March month after it; 1 and
18 January are own holidays.

Worked examples, each checked against an independent reference
implementation in the gate, are in `examples/data/commodity_swap/` (see its
README).

## Commodity curves from futures quotes

The endpoint builds a futures contract's month prices from futures prices
(a quote sheet with gaps, illiquid back months), from average-price
quotes (the fixed price of an average swap over a month, a quarter or a
year) and from basis quotes to another contract; it also builds a spot
price's forward points from average-price quotes (below, "Spot price
builds"). It takes the contract in the shape `pricing.commodity.contracts[]` of
`/price-commodity-swap` takes and returns the same contract with every live
month priced, so the result pastes into a swap request as is, together with
a report of how each month was obtained. Nothing is stored: the caller sends
the quotes and receives the contract.

### Request

```json
{
  "pricing": { "as_of_date": "2026-11-13" },
  "curves": [
    { "contract": { "id": "SYN_CL", "pricing_calendar": "WeekendsOnly", "months": [ ... ] },
      "interpolation": "Linear",
      "extrapolate_flat": false } ]
}
```

| Field | Meaning |
| --- | --- |
| `pricing` | `as_of_date` (the valuation date) and `calendar_overrides` are read, and `rates.curves` when an average quote names a `discounting_curve` (otherwise no curve is needed). `pricing.commodity` is a `400`: the contracts to build are given under `curves`. Required. |
| `curves[].contract` | A `CommodityContractSpec`, exactly as in the swap request (`id`, `pricing_calendar`, `pricing_holidays`, `months`, `fixings`; same rules: months `YYYY-MM` ascending, last trading dates ascending, finite prices). A month with a `price` is a futures quote. Exactly one of `contract` and `spot` (a `400` otherwise). |
| `curves[].spot` | A `CommoditySpotSpec` to build instead of a contract (below, "Spot price builds"). |
| `curves[].basis` | Contract builds: the contract is a basis to another contract of the request (below, "Basis contracts"). Optional. |
| `curves[].interpolation` | How a live month without a price is read from the quoted live months (a `CommodityCurveInterpolation`, its own list, not the rate-curve `Interpolator`): `Linear`, `LogLinear`, `BackwardFlat`, `ForwardFlat`, `KrugerCubic` or `NaturalCubic` (below). Required as soon as a live month has no price; not read when every live month is quoted. |
| `curves[].extrapolate_flat` | When `false` (the default), a live month without a price before the first quoted live month or after the last one is a `400` naming the month; when `true` it takes the nearest quote, whatever the method (no method is continued beyond the quotes). |
| `curves[].average_quotes` | Average-price quotes (below), solved together with the month prices. Optional. |
| `curves[].rule` | `Flat` or `Smooth`: how to choose when the quotes do not determine every month they touch (below). Required then, with no default; otherwise validated, echoed, and without effect. |
| `include_details` | When `true`, each report adds every average quote's weights and every determined month's sensitivity to every input quote. Default `false`. |

`curves` is required and non-empty; results come back in request order.

An average quote (`CommodityAverageQuote`):

| Field | Meaning |
| --- | --- |
| `price` | The quoted fixed price. Presence-required. |
| `periods` | The periods, exactly as on a swap leg (generated or explicit). One period: a month, or a quarter settled once. Several: a quarter or a year settled per month. Required. |
| `nearby`, `roll_days_before_expiry` | The contract month averaged, as on `FuturesFloatingPrice`. Presence-required on a contract build; a `400` on a spot build (a spot price has no months). |
| `quantity_basis` | `PerPeriod` or `PerPricingDay`, as on a swap leg. Required with several periods. |
| `payment_calendar`, `payment_lag`, `payment_convention` | Each period's payment, as on a swap leg. Required with several periods. |
| `discounting_curve` | Id of a `pricing.rates.curves` curve (`404` when unknown). Required with several periods. |

With one period the payment terms, `quantity_basis` and
`discounting_curve` may be left out: the discount factor cancels in a
one-period quote. When given they are validated and used. No spread on the
quote.

### The rule

A month is **live** when its last trading date is on or after the valuation
date: those are the months a swap can read from today's prices (a pricing
day on or after the valuation date reads a month whose last trading date is
on or after that day; earlier days read fixings). For one contract:

- the quoted live months are the nodes, each placed on its last trading
  date; the axis is `x = calendar days from the valuation date / 365`
  (Actual/365 Fixed; any affine change of `x` gives the same prices);
- a live month without a price, between two quotes `(x0, p0)` and
  `(x1, p1)`, takes the nodes read at its own last trading date `x`:

| Method | Price |
| --- | --- |
| `Linear` | `p0 + (p1 - p0) (x - x0) / (x1 - x0)`: straight line between the two neighbouring quotes. |
| `LogLinear` | `exp` of the straight line in `log(price)` between the two neighbouring quotes. Every quoted live price must be `> 0` (a `400` naming the month otherwise). |
| `BackwardFlat` | `p1`, the next quote. |
| `ForwardFlat` | `p0`, the previous quote. |
| `KrugerCubic` | A piecewise cubic through all the quotes that limits overshoot between them: the slope at a quote is the harmonic mean of the slopes of the two neighbouring segments (0 where they change sign); at the first and the last quote it is `(3 x end segment slope - next quote's slope) / 2`. |
| `NaturalCubic` | The natural cubic spline through all the quotes: smooth (continuous second derivative, 0 at the first and the last quote) but it can overshoot between quotes. |

  `Linear`, `BackwardFlat` and `ForwardFlat` read the quotes exactly as a
  spot price's forward points are read in the swap request
  (`spot_prices[].interpolation`). The two cubics use every quote, not only
  the two neighbours, so a new quote moves filled months elsewhere in the
  strip; with two quotes both are the straight line;
- before the first or after the last quoted live month: a `400` naming the
  month, or the nearest quote with `extrapolate_flat` (never a method
  continued);
- quoted months are returned unchanged; months whose last trading date is
  before the valuation date (expired) are returned as sent, with or without
  a price, and are never used as quotes; `fixings`, `pricing_calendar` and
  `pricing_holidays` are returned as sent.

When every live month is quoted the build returns the contract unchanged.
The calendar plays no part in the fill (calendar days), so
`calendar_overrides` change nothing in the fill (they do change the pricing
days an average quote reads).

### Average-price quotes: one linear system

An average quote says: a swap paying the quote and receiving the average of
the contract over the quote's pricing days is worth zero. That swap's value
is linear in the month prices, so each quote is one equation,

```
quote = constant + sum over months of weight_m x price_m
```

where `weight_m` is the share of the quote's pricing days that read month
`m`, each period counted with its quantity and its discount factor (the
swap's delta to the month divided by the sum of quantity x discount over
the periods still to be paid), and `constant` is the part already fixed
(pricing days before the valuation date, read from the contract's
`fixings`). The engine gets the weights from the swap pricer itself, so a
quote and a swap count pricing days, rolls and payments the same way.

- **Unknowns**: the live months touched by a quote, that is, a month with a
  `price` (a direct quote) or a month that some average quote reads.
- **Equations**: the direct prices in month order, then the average quotes
  in request order. All are solved together. An average quote that the
  earlier ones already determine is `Redundant` when its value agrees with
  what they imply (within 1e-8 x max(1, |quote|)). Otherwise the build is
  refused: a `400` naming the quote, the value the others imply, the quoted
  value, the gap and the quotes it is determined by. There is no best fit.
- **Unique**: the quotes determine every touched month.
- **Underdetermined**: they do not, and `rule` is required (a `400` listing
  the months they leave open otherwise):
  - `Flat`: months touched by the same set of quotes (a direct price
    counts) share one price. If that still leaves a month open, or can no
    longer reprice every quote exactly, it is a `400`.
  - `Smooth`: among all the solutions that reprice every quote exactly, the
    one with the least sum of squared second divided differences over the
    touched months placed on their last trading dates (`x` = days from the
    valuation date / 365): `((p[i+1] - p[i]) / (x[i+1] - x[i]) - (p[i] -
    p[i-1]) / (x[i] - x[i-1])) / (x[i+1] - x[i-1])`, as for a spot build.
    If the quotes do not fix a level and a slope that is not unique and it
    is a `400` suggesting `Flat`.
- A touched month is `Solved` when the quotes alone determine it, whatever
  the rule, and `Assumed` when its price comes from the rule.
- The live months no quote touches are then filled with `interpolation`
  between the determined months (quoted, solved or assumed), exactly as
  above.

**Worked example** (`examples/data/commodity_curve/`, synthetic data). A
contract whose months expire on the last pricing day of their own calendar
month, so each calendar month reads exactly one contract month. As of 13
November 2026, one-month quotes for January and February and a
first-quarter quote paid monthly five US business days after each month and
discounted on a synthetic curve. The quarter's weights are 0.334453,
0.333400 and 0.332147 (discounting, equal monthly quantity):

- **A**: January 50, February 52, Q1 53. Three equations, three months,
  status `Unique`: January 50, February 52, March 57.024603 (not 57: the
  later months weigh less).
- **B**: the same plus a March quote of 58: a `400` on
  `curves[0].average_quotes[3]`: the others imply 57.024603, it quotes 58,
  a gap of 0.975397, determined by `average_quotes[0]`, `[1]` and `[2]`.
- **C**: January 50 and Q1 53 only. Two equations for three months: a
  `400` asking for `rule` and naming 2027-02 and 2027-03. With `Flat`
  February and March both come out at 54.507573; with `Smooth` the three
  months lie on a line in time (their last trading dates), February
  52.838206 and March 56.183235. Both reprice the quarter exactly.

**Fragile builds.** A strip bootstrapped from chained monthly averages can
be ill-conditioned: when each calendar month reads two contract months, a
small change in one quote is passed down the strip and grows.
`examples/data/commodity_curve/synthetic_average_quotes_monthly_strip.json`
recovers a smooth strip from quotes computed from it, but the same quotes
rounded to the cent
(`synthetic_average_quotes_monthly_strip_rounded_fragile.json`) give back
months from 42.62 to 100.84 that still reprice every quote exactly. The
report's `max_sensitivity` (with `include_details`) shows it: about 8,171
on both builds, a month moving up to 8,171 times a change in a quote.

### Spot price builds

With `spot` instead of `contract`, the entry builds a spot price's forward
points, in the shape `pricing.commodity.spot_prices[]` of a swap request
takes (`id`, `pricing_calendar`, `pricing_holidays`, `interpolation`,
`extrapolate_flat`, `points`, `fixings`):

- each point is a node on its date: a point with a `price` is a direct
  price (as a priced month of a contract), a point without one is an
  unknown;
- the average quotes average the spot price over their pricing days, read
  from the points by the spot's own `interpolation` and `extrapolate_flat`
  exactly as the swap pricer reads them (a pricing day outside the points
  without `extrapolate_flat` is the swap's `400`, here with `details`
  `DateOutsideRange` and the day);
- unknowns, equations, `Redundant`, conflicts and `Flat` are as for a
  contract; `Smooth` minimises the squared second divided differences on
  the date axis (`x` = days from the valuation date / 365), so points
  spaced unevenly are compared by slope, not by index;
- a point no quote reads is then filled from the determined points with
  the spot's `interpolation` (`Interpolated`, or `Extrapolated` with
  `extrapolate_flat`; outside without it, a `400` naming the date). Points
  before the valuation date are nodes like the others (the swap pricer
  interpolates between them);
- `curves[].interpolation` is a `400` on a spot build (the spot has its
  own); `nearby` and `roll_days_before_expiry` on a quote are a `400`;
- the response row has `spot` (paste it into `pricing.commodity.spot_prices`)
  instead of `contract`, and the report lists `points[]{date, price, source,
  sensitivities}` instead of `months`; sensitivities and weights name a
  point by `date`.

A strip of one-month quotes with one point at each month's last pricing day
(the first one pinned by a direct price, `extrapolate_flat` to hold it before
that day) reproduces the independent reference values of the same strip to
1e-9 in price (`examples/data/commodity_curve/synthetic_spot_*.json`).

### Basis contracts and basis spot prices

`basis` on a contract build prices the contract as another contract of the
same request (its base) plus a basis; on a spot build, the spot price as
another spot price of the request plus a basis (below the table):

| Field | Meaning |
| --- | --- |
| `base` | Id of another `curves[]` entry with a `contract`. It is built first, whatever the order in the request (results still come back in request order); a fully priced contract entry is how a finished base is given. Unknown: a `404`. A spot entry, two contracts with that id, the contract itself or a cycle of bases: a `400`. Required. |
| `base_price` | `SameMonth` or `MonthAverage`: how a month's base price is read. Presence-required. |
| `base_month_offset` | `SameMonth`: the base month is the basis month minus this many months (`>= 0`, default 0). A `400` with `MonthAverage`. |
| `base_nearby`, `base_roll_days_before_expiry` | `MonthAverage`: the base month averaged and its roll, as on `FuturesFloatingPrice`. Required with `MonthAverage`, a `400` with `SameMonth`. |
| `quotes[]` | `{month, value}`: the month's price is base price + `value` (a basis quoted as base minus a value is sent negated). |

- **Base price** of a month M. `SameMonth`: the base month
  M - `base_month_offset`, its built price when live, its fixing on its last
  trading date when expired (a `400` when the base does not list it or has
  no such fixing). `MonthAverage`: the average of the base contract over the
  pricing days of calendar month M (`base_nearby`, roll), computed by the
  swap pricer, fixings included.
- Every live month of the basis contract needs a base price (a `400` naming
  the month, the base entry and the base month otherwise).
- A basis quote gives its month a direct price (source `Basis`) that enters
  the linear system like a futures price, so average quotes can be solved on
  top of basis quotes. A month with both a `price` and a basis quote, or a
  basis quote on an expired month, is a `400`.
- The months left are filled on the **basis** (price - base price of the
  determined months) with `interpolation` and `extrapolate_flat`, on the
  basis contract's last trading dates, then their base price is added back.
  `LogLinear` reads the log of the basis: a basis `<= 0` at a node is a
  `400`.
- Each report month adds `base_price` and `basis`. With `include_details`
  the sensitivities of a determined month list the entry's own inputs, then
  the inputs of its base (and of the base's base), each with `curve`, the
  base entry's index in `curves`: computed by central differences of the
  chain rebuilt with that input moved by `1e-6 x max(1, |input|)`.

**Basis on a spot build.** `basis.base` names another `spot` entry (a
`contract` entry is a `400`, `BaseNotSpot`). A point's base price is the
base spot read on the point's date (its interpolation and
`extrapolate_flat`; outside its points without extrapolation, a `400`
`BaseNotDetermined` naming the date). `basis.quotes[]` are `{date, value}`
on dates of the spot's points (a `400` otherwise): the point's price is
base + value (source `Basis`). `base_price`, `base_month_offset`,
`base_nearby`, `base_roll_days_before_expiry` and a quote's `month` are a
`400` on a spot build (a contract build refuses a quote's `date`). The
points no quote determines are filled on their basis with the spot's own
interpolation, then the base is added back; report points add `base_price`
and `basis`.

**A spread quoted as a difference of averages.** On a basis build an
average quote with `versus_base: true` quotes `price` = this curve's
average over its periods minus the base's average over the same periods,
each with the quote's quantities, payments and discounting (the difference
of the two fair fixed prices). On a contract build the base side is read
with `base_nearby` / `base_roll_days_before_expiry` (required then; refused
without `versus_base` and on spot builds). The base is built first, so the
base side is a constant and the quote is one linear equation on this
curve, solved with the others; its `repriced` is the difference of the two
fair prices. A swap receiving this curve's average and paying the base's
average plus the quoted spread is worth zero.

The six basis cases of the independent reference (full strip, gaps, basis
subtracted, month offset, month average, same month) reproduce its month
prices to 1e-9 and its swap values to 1e-6. The reference shifts the base
month twice for a month offset of 1; the same base months are read here with
`base_month_offset` 2.

### Response

| Field | Meaning |
| --- | --- |
| `curves[].contract` | The request's contract with the built prices: paste it into `pricing.commodity.contracts` of a `/price-commodity-swap` request unchanged. |
| `curves[].report.status` | `Unique` or `Underdetermined`. |
| `curves[].report.rule` | The rule sent (absent when none was sent). |
| `curves[].report.unknowns`, `equations`, `rank` | Months the quotes touch; direct prices plus average quotes; independent equations. |
| `curves[].report.max_repricing_difference` | Largest absolute `difference` over the average quotes (0 without any). |
| `curves[].spot` | Spot builds, instead of `contract`: the request's spot with every point priced. |
| `curves[].report.points[]` | Spot builds, instead of `months`: every point in date order, `date`, `price`, `source`, and `sensitivities` as for months. |
| `curves[].report.months[]` | Every live month in contract order: `month`, `price`, `source` (`Quoted`, `Solved`, `Assumed`, `Interpolated`, `Extrapolated`, `Basis`); on a basis contract also `base_price` and `basis`. With `include_details`, a `Quoted`, `Solved` or `Assumed` month adds `sensitivities[]`: one entry per input quote (`month` for a direct price, `average_quote` for an average quote's index) with `value`, the change of the month's price per unit change of that quote. |
| `curves[].report.average_quotes[]` | Every average quote in request order: `repriced` (its fair fixed price on the built contract, priced as a swap), `difference` (`repriced` - quoted), `status` (`Used` or `Redundant`). With `include_details`: `weights[]{month, weight}` and `constant`, the quote's equation (`quoted = constant + sum of weight x price`). |
| `curves[].report.max_sensitivity` | With `include_details`: the largest absolute sensitivity. A large value means some month moves a lot for a small change of a quote: the build is fragile. |

The quotes and the filled months price the swap like any other month: a
swap's delta to a filled month is a delta to that month's price, not to the
quotes it was read from.

### Rejected requests

Each is a `400` naming the build (`curves[1]...`) and the field once: an
empty or absent `curves`; `pricing.commodity` present; a contract field
missing or malformed (`curves[0].contract.months[2].last_trade_date
is required`, an invalid date, a missing `pricing_calendar`, a fixing
without `value`); the contract's own rules
(`curves[0].contract.months[3].last_trade_date ... is not after ...`, a month
not `YYYY-MM`, a non-finite price, two fixings of one month on one day);
`interpolation` missing while a live month has no price
(`curves[0].interpolation is required: live months without a price (...)`);
an `interpolation` value not in the list above; `LogLinear` with a quoted
live price `<= 0` (`curves[0].contract.months[3] (2027-02): price 0 must be
> 0 for interpolation LogLinear ...`); no live month with a price while one must be
filled; a month to fill outside the quoted live months with
`extrapolate_flat` false (`curves[0].contract.months[13] (2027-12):
last_trade_date ... is after the last quoted live month ...`); a filled
price that is not finite. For average quotes: a missing `price`,
`periods`, `nearby` or `roll_days_before_expiry`; a quote of several periods
without `quantity_basis`, a payment term or `discounting_curve`
(`curves[0].average_quotes[2].quantity_basis is required for a quote of 3
periods`); periods, `nearby` or a roll the swap leg would refuse; a quote
with no live month left (every day fixed or every period paid); a conflict
(above); `rule` missing for an underdetermined system; `Flat` or `Smooth`
without one exact solution. An unknown `discounting_curve` is a `404`
(`curves[0].average_quotes[2].discounting_curve: discounting curve not
found: ...`).

### Refused builds: details

A `400` of this endpoint keeps `error`, `code`, `code_name` and `message` and
adds `details` (also on gRPC, see "gRPC callers"): structured fields a
program can act on, only those that apply.

| Field | Meaning |
| --- | --- |
| `reason` | Why the build was refused (table below). |
| `curve` | Index in `curves` (absent for a field outside `curves`). |
| `path` | The request field the refusal is about, as the message names it (`curves[0].average_quotes[1].nearby`, `curves[0].rule`, `curves[0].contract.months[3].last_trade_date`). |
| `average_quote` | Index in `average_quotes` when the refusal is about one average quote. |
| `month` | The month (`YYYY-MM`) when it is about one month. |
| `months` | The months it is about when there are several. |
| `implied_value`, `quoted_value`, `gap` | `QuoteConflict`: the value the other inputs imply, the quoted value and `quoted_value - implied_value`, at full double precision. |
| `depends_on` | `QuoteConflict`: the inputs the quote is determined by, each `{"month": "YYYY-MM"}` (a direct month price), `{"date": "YYYY-MM-DD"}` (a spot point's price) or `{"average_quote": k}`. |
| `rule` | The rule that was applied, when the refusal is specific to it. |
| `date`, `dates` | Spot builds: the point or pricing day (`YYYY-MM-DD`) it is about, or several; the swap pricer's refusals: the day. |
| `base_curve`, `base_month` | Basis contracts: the index of the base entry in `curves` and the base month that has no price. |
| `cycle` | `BasisCycle`: the indices in `curves` of the entries whose bases form the cycle. |

| `reason` | Fields | When |
| --- | --- | --- |
| `QuoteConflict` | `average_quote`, `implied_value`, `quoted_value`, `gap`, `depends_on` | An average quote the earlier inputs determine disagrees with them. Setting it to `implied_value`, or removing it, lets the build through. |
| `RuleRequired` | `months` (the months the quotes leave open) | The system is underdetermined and no `rule` was sent. |
| `FlatCannotResolve` | `rule`, `months`; `average_quote` or `month` and `gap` when a quote is no longer repriced | `Flat` leaves months open or cannot reprice every quote. |
| `SmoothNotUnique` | `rule`, `months` | `Smooth` has no unique solution. |
| `MonthOutsideRange` | `month` (the one in the message), `months` (every month outside) | A month to fill lies outside the determined months and `extrapolate_flat` is false. |
| `QuoteHasNoLiveMonth` | `average_quote` | Every pricing day of the quote is fixed or every period is paid. |
| `NonPositivePrice` | `month` | `LogLinear` with a price `<= 0`. |
| `InterpolationRequired` | `months` (the months to fill) | Months to fill and no `interpolation`. |
| `NoPricedMonth` | `months` | Months to fill and no determined month. |
| `NotFinite` | `month` | A solved or filled price is not finite. |
| `DateOutsideRange` | `date`; `dates`, `average_quote` when they apply | Spot builds: a quote's pricing day or a point to fill lies outside the determined points and `extrapolate_flat` is false. |
| `NoPricedPoint` | `dates` | Spot builds: points to fill and no determined point. |
| `UnknownBase` | `path` | `404`: no contract entry has the `basis.base` id. |
| `BaseNotContract` | `path` | The base is a spot entry, or several contract entries have its id. |
| `BasisCycle` | `cycle`, `base_curve` | A contract is its own base, or bases form a cycle. |
| `BaseNotDetermined` | `month`, `base_curve`, `base_month` | A live month's base price cannot be read (base month not listed, expired without its fixing, or the average not computable). |
| `BasisAndPrice` | `month` | A month has both a `price` and a basis quote. |
| `BasisOnExpiredMonth` | `month` | A basis quote on an expired month. |
| `BaseNotSpot` | `path` | A spot basis whose base is a contract, or several spot entries have its id. |
| `MissingFixing`, `MonthWithoutPrice`, `MonthNotListed`, `NoPricingDay` | `average_quote`, `date`, `month` when they apply; `path` the quote's period | The swap pricer's refusals on an average quote's days: a day before the valuation date without its fixing, a month read without a price, a day needing a month after the last listed one, a period without a pricing day. |
| `UnknownDiscountingCurve` | `average_quote`, `path` | `404`: a quote's `discounting_curve` is not in `pricing.rates.curves`. |
| `InvalidInput` | `path`, `curve` and `average_quote` when known | A field missing or malformed, or a value a rule refuses (a quote's periods, `nearby`, roll, a missing payment field, a contract's months or fixings, a spot's points, a basis field). |

Example (case B above):

```json
{
  "error": "curves[0].average_quotes[3]: conflicts with the other quotes: they imply 57.0246026561, it quotes 58, a gap of 0.975397343879 (it is determined by average_quotes[0], average_quotes[1], average_quotes[2])",
  "code": 3,
  "code_name": "INVALID_ARGUMENT",
  "message": "curves[0].average_quotes[3]: conflicts with ...",
  "details": {
    "reason": "QuoteConflict", "curve": 0, "path": "curves[0].average_quotes[3]",
    "average_quote": 3, "implied_value": 57.024602656121..., "quoted_value": 58,
    "gap": 0.975397343879..., "depends_on": [{"average_quote": 0}, {"average_quote": 1}, {"average_quote": 2}]
  }
}
```

Without `details`: errors the gateway finds before the engine (malformed
JSON, an unknown enum name, a field the schema marks required). Besides this
endpoint only `/price-commodity-swap` returns `details` (its own reasons,
above).

Field paths are plain request paths everywhere
(`curves[0].contract.months[3].last_trade_date`, `curves[0].spot.points[2].date`,
`curves[0].average_quotes[1].periods[0]`); a refusal about a quote's days
names the quote's period.

### Example

Synthetic data
(`examples/data/commodity_curve/synthetic_linear_gaps.json`): five quotes
among thirteen live months, valued on 13 November 2026; the November month
expired on 20 October and has no price.

Request:

```json
{
  "pricing": { "as_of_date": "2026-11-13" },
  "curves": [ {
    "contract": {
      "id": "SYN_CL", "pricing_calendar": "WeekendsOnly",
      "pricing_holidays": ["2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-07-05", "2027-09-06"],
      "months": [
          {"month": "2026-11", "last_trade_date": "2026-10-20"},
          {"month": "2026-12", "last_trade_date": "2026-11-20", "price": 60.0},
          {"month": "2027-01", "last_trade_date": "2026-12-21", "price": 60.4},
          {"month": "2027-02", "last_trade_date": "2027-01-20"},
          {"month": "2027-03", "last_trade_date": "2027-02-22", "price": 61.0},
          {"month": "2027-04", "last_trade_date": "2027-03-22"},
          {"month": "2027-05", "last_trade_date": "2027-04-20"},
          {"month": "2027-06", "last_trade_date": "2027-05-20", "price": 61.5},
          {"month": "2027-07", "last_trade_date": "2027-06-22"},
          {"month": "2027-08", "last_trade_date": "2027-07-20"},
          {"month": "2027-09", "last_trade_date": "2027-08-20"},
          {"month": "2027-10", "last_trade_date": "2027-09-21"},
          {"month": "2027-11", "last_trade_date": "2027-10-20"},
          {"month": "2027-12", "last_trade_date": "2027-11-19", "price": 62.1} ],
      "fixings": [{"month": "2026-12", "date": "2026-11-02", "value": 59.0}, {"month": "2026-12", "date": "2026-11-03", "value": 59.25}] },
    "interpolation": "Linear",
    "extrapolate_flat": false } ]
}
```

Response (the holidays and fixings, returned as sent, are shortened here):

```json
{
  "curves": [ {
    "contract": {
      "id": "SYN_CL", "pricing_calendar": "WeekendsOnly",
      "pricing_holidays": [ "...as sent..." ],
      "months": [
          {"month": "2026-11", "last_trade_date": "2026-10-20"},
          {"month": "2026-12", "last_trade_date": "2026-11-20", "price": 60.0},
          {"month": "2027-01", "last_trade_date": "2026-12-21", "price": 60.4},
          {"month": "2027-02", "last_trade_date": "2027-01-20", "price": 60.685714285714},
          {"month": "2027-03", "last_trade_date": "2027-02-22", "price": 61.0},
          {"month": "2027-04", "last_trade_date": "2027-03-22", "price": 61.16091954023},
          {"month": "2027-05", "last_trade_date": "2027-04-20", "price": 61.327586206897},
          {"month": "2027-06", "last_trade_date": "2027-05-20", "price": 61.5},
          {"month": "2027-07", "last_trade_date": "2027-06-22", "price": 61.608196721311},
          {"month": "2027-08", "last_trade_date": "2027-07-20", "price": 61.7},
          {"month": "2027-09", "last_trade_date": "2027-08-20", "price": 61.801639344262},
          {"month": "2027-10", "last_trade_date": "2027-09-21", "price": 61.906557377049},
          {"month": "2027-11", "last_trade_date": "2027-10-20", "price": 62.001639344262},
          {"month": "2027-12", "last_trade_date": "2027-11-19", "price": 62.1} ],
      "fixings": [ "...as sent..." ] },
    "report": {
      "status": "Unique", "unknowns": 5, "equations": 5, "rank": 5,
      "max_repricing_difference": 0.0,
      "months": [
          {"month": "2026-12", "price": 60.0, "source": "Quoted"},
          {"month": "2027-01", "price": 60.4, "source": "Quoted"},
          {"month": "2027-02", "price": 60.685714285714, "source": "Interpolated"},
          ...
          {"month": "2027-12", "price": 62.1, "source": "Quoted"} ],
      "average_quotes": [] } } ]
}
```

The February month, last traded on 20 January, lies 30 of the 63 days from
the January quote (21 December, 60.40) to the March quote (22 February,
61.00): `60.40 + 0.60 x 30 / 63 = 60.685714...`. More examples are in
`examples/data/commodity_curve/` (see its README).

## Caps, floors and collars

`POST /price-cap-floor` prices caps, floors and collars on an IBOR leg
(`PriceCapFloorRequest`: `pricing` plus `cap_floors[]`, each a `CapFloor`
with the ids of its `discounting_curve`, `forwarding_curve`, `volatility`
(an `OptionletVolSpec`) and `model` (a `CapFloorModelSpec`: `Black`,
`ShiftedBlack` or `Bachelier`, matched to the vol's type and displacement)
and `include_details`).

| Field | Meaning |
| --- | --- |
| `cap_floor_type` | `Cap`, `Floor` or `Collar`. Presence-required. |
| `notional` | Presence-required, `> 0`. |
| `strike` | The strike of a cap or a floor; for a collar, the CAP strike. Presence-required (may be negative). |
| `floor_strike` | The floor strike of a collar: required with `Collar` and `<= strike`; must be absent for a `Cap` or a `Floor`. |
| `schedule`, `index`, `day_counter`, `business_day_convention` | The IBOR leg: `QuantLib::IborLeg(schedule, index)` with the trade-level payment day counter and payment adjustment; the index projects off `forwarding_curve`. |

A collar is `QuantLib::Collar(leg, {strike}, {floor_strike})`: long the cap,
short the floor, on the same leg, curves, vol and engine, so its `npv` is the
cap's `npv` minus the floor's from two separate requests (a gate test holds
the identity to 1e-10 relative). The response carries `npv`, `atm_rate`
(the leg's ATM rate on the discounting curve) and, with `include_details`,
one `cap_floor_lets[]` row per unpaid period (`payment_date`,
`accrual_start_date`, `accrual_end_date`, `fixing_date`, `forward_rate`,
`discount`). For a collar the row is the same period for the caplet and the
floorlet; the strikes are the request's `strike` and `floor_strike`,
identical on every row, so they are not repeated per row. The row's `strike`
and `price` fields are not populated in this version (`0.0` for every type).

Rejected (`400`): a missing `cap_floor_type`, `notional`, `strike`,
`day_counter`, `business_day_convention` or `schedule`; `Collar` without
`floor_strike` or with `floor_strike > strike`; `floor_strike` on a `Cap`
or a `Floor`; a model / vol-type mismatch (`Bachelier` needs a `Normal`
vol, `Black` a zero displacement, `ShiftedBlack` a positive one). A missing
curve, vol, model or index id is a `404`.

## Equity options

`POST /price-equity-option` prices options on one equity underlying
(`PriceEquityOptionRequest`: `pricing` plus `options[]`, each an
`EquityOption` with the ids of its `discounting_curve`, `volatility` (a
Black vol: `BlackVolSpec`, `SviVolSpec` or `SsviVolSpec`) and `model` (an
`EquityVanillaModelSpec`)) on QuantLib's Black-Scholes-Merton process.

| Payoff / feature | Engine | Vol |
| --- | --- | --- |
| Plain vanilla, European | `AnalyticEuropeanEngine` (`AnalyticDividendEuropeanEngine` with discrete dividends), or binomial CRR | Any Black vol: read at the strike and expiry. |
| Plain vanilla, American or Bermudan | `FdBlackScholesVanillaEngine` | Any Black vol. |
| Cash-or-nothing / asset-or-nothing, European | `AnalyticEuropeanEngine` | Constant or `AtmMatrix2D` (term) only. |
| Cash-or-nothing / asset-or-nothing, American | `AnalyticDigitalAmericanEngine` | Constant or `AtmMatrix2D` (term) only. |
| `barrier` (plain vanilla payoff, European exercise, continuous monitoring) | `AnalyticBarrierEngine` | Constant or `AtmMatrix2D` (term) only. |

The digital and barrier engines read ONE Black vol, at the strike. On a vol
that depends on strike (a `SmileCube3D` or `SurfaceFromPrices` grid, an
`SviVolSpec`, an `SsviVolSpec`) a digital priced that way misses the skew
term: a cash-or-nothing call is minus the strike derivative of the call
price, which carries `-vega x dσ/dK` next to the Black digital. A barrier
priced that way is a flat-vol barrier, not the surface's. Both are
therefore a `400` on a strike-dependent vol, naming the vol id and the
payoff or product: send a Constant or an `AtmMatrix2D` vol for them (for
example the surface's vol at the strike, if that is the reading wanted).
Plain vanilla options price on every Black vol.

Rejected (`400`) besides: a digital with discrete dividends or Bermudan
exercise; a barrier with a digital payoff, a non-European exercise,
discrete dividends, `Discrete` monitoring or a model other than
`BlackScholesAnalytic`; a digital or an American / Bermudan option with a
model other than `BlackScholesAnalytic`. A missing curve, vol, model or
underlying id is a `404`.

## Structured notes

`POST /price-structured-note` prices notes on baskets of equity indices by
Monte Carlo: autocallables (classic, snowball, step-down), Phoenix coupons
with or without memory, low-hurdle finals, reverse convertibles, European or
daily-close capital barriers with geared puts, and upside participation.
There is one declarative payoff: a strip of observation events, each with
an optional autocall trigger, an optional coupon trigger and a coupon, a
coupon carry rule and a capital-protection block; every product shape is a
configuration of those fields, never a product of its own. Market data is
the shared `pricing` block: `EquityUnderlyingSpec` (spot, dividend curve,
currency), `VolSurfaceSpec` with a `BlackVolSpec` (constant, term or
strike x expiry surface) or an `SviVolSpec` (SVI slices), yield curves, `FxSpotSpec` and the correlation
matrices of "Correlation matrices". Nothing product-specific is in
`pricing`. The two factsheet transcriptions and the synthetic cases are in
`examples/data/structured_note/` (its README maps every factsheet line to a
field; every market number there is a placeholder).

### Request

```json
{
  "pricing": { "as_of_date": "2026-10-21",
               "quotes": [ { "id": "SPX_SPOT", "kind": "Price", "value": 6000.0, "quote_type": "Curve" }, "..." ],
               "rates": { "curves": [ { "id": "USD_SOFR_OIS", "...": "OIS helpers" },
                                      { "id": "SPX_DIV", "...": "flat 2 % zero curve" },
                                      { "id": "CHF_FLAT", "...": "CHF rate curve (quanto drift)" } ] },
               "volatility": { "vol_surfaces": [ { "id": "SPX_VOL", "payload_type": "BlackVolSpec",
                                                   "payload": { "base": { "shape": "Constant", "constant_vol": 0.2, "...": "..." } } },
                                                 { "id": "CHFUSD_VOL", "...": "FX vol, Constant or term" } ] },
               "equity": { "equity_underlyings": [ { "id": "SPX", "currency": "USD", "spot_quote_id": "SPX_SPOT",
                                                     "dividend_yield_curve_id": "SPX_DIV" },
                                                   { "id": "SMI", "currency": "CHF", "...": "..." } ] },
               "fx": { "spots": [ { "id": "CHFUSD_SPOT", "base_currency": "CHF", "quote_currency": "USD", "rate": 1.25, "...": "..." } ] },
               "correlations": { "matrices": [ { "id": "QUAD_INDEX_CORR", "labels": ["SMI", "SPX", "SX5E", "NKY"],
                                                 "values": { "n_rows": 4, "n_cols": 4, "values": [ 1.0, 0.6, "..." ] } } ] } },
  "notes": [
    {
      "trade_id": "XS2741509801",
      "currency": "USD",
      "notional": 1000.0,
      "underlyings": [
        { "underlying_id": "SMI", "volatility_id": "SMI_VOL", "initial_level": 12000.0,
          "quanto": { "discounting_curve": "CHF_FLAT", "fx_spot_id": "CHFUSD_SPOT",
                      "fx_volatility_id": "CHFUSD_VOL", "fx_underlying_correlation": -0.1 },
          "historical_levels": [ { "date": "2026-06-29", "value": 11400.0 } ] },
        { "underlying_id": "SPX", "volatility_id": "SPX_VOL", "initial_level": 6000.0,
          "historical_levels": [ { "date": "2026-06-29", "value": 6300.0 } ] },
        "..."
      ],
      "performance_rule": "WorstOf",
      "events": [
        { "observation_date": "2025-12-29", "coupon": 0.07 },
        { "observation_date": "2026-06-29", "payment_date": "2026-07-06", "autocall_trigger": 1.0, "coupon": 0.07 },
        "...",
        { "observation_date": "2031-06-27", "payment_date": "2031-07-07", "autocall_trigger": 1.0, "coupon": 0.07 }
      ],
      "coupon_rule": { "memory": true, "pay_only_on_call": true },
      "capital": { "barrier": 0.6, "monitoring": "European", "put_strike": 1.0, "participation": 1.0 },
      "maturity_payment_date": "2031-07-07",
      "discounting_curve": "USD_SOFR_OIS",
      "funding_spread_bp": 100.0,
      "correlation_id": "QUAD_INDEX_CORR",
      "monte_carlo": { "paths": 65536, "seed": 42, "sequence": "Sobol", "antithetic": true, "brownian_bridge": true }
    }
  ],
  "diagnostics": { "market": true, "decomposition": true, "checks": true, "distribution": true, "timing": true, "sample_paths": 3 }
}
```

`StructuredNote` (one per entry of `notes`, priced on its own; paths are not
shared between notes):

| Field | Meaning |
| --- | --- |
| `trade_id` | Echoed in the response. Required. |
| `currency` | ISO code of the note: coupons, redemption and NPV. Required. |
| `notional` | Coupons and the redemption are fractions of it. Presence-required, `> 0`. |
| `underlyings[]` | The basket, at least one entry, ids distinct. Each: `underlying_id` (an `EquityUnderlyingSpec`, whose `currency` is required here), `volatility_id` (a `VolSurfaceSpec` with a `BlackVolSpec` or an `SviVolSpec` payload: constant or term vols step exactly between observation dates; a strike x expiry grid or SVI slices make the simulation Dupire local-vol and require `monte_carlo.steps_per_year`; `POST /calibrate-vol-surface` returns both forms from listed option quotes, ready to paste — see "Volatility surface from option quotes"), `initial_level` (the strike fixing every performance `S(t) / initial_level` is measured against; presence-required, `> 0`), `quanto` (present iff the underlying's currency differs from the note's: `discounting_curve` = the rate curve of the underlying's currency, `fx_spot_id` = an `FxSpotSpec` quoting the two currencies in either direction, used as quoted and only as the level the FX vol is read at, `fx_volatility_id` = a constant or term `BlackVolSpec`, `fx_underlying_correlation` in `[-1, 1]`, presence-required: the correlation with the FX rate quoted as note-currency units per one unit of the underlying's currency, USD per CHF for a CHF index in a USD note, see "Pricing conventions"), `historical_levels[]` (`{date, value}` closes on past dated observation dates; a past observation without one is a `400` naming the date). |
| `performance_rule` | `WorstOf`, `BestOf` or `Average` of the underlyings' performances. Presence-required. |
| `events[]` | Strictly increasing `observation_date`s; the last is the final observation. `autocall_trigger` present: `perf >= trigger` ends the note (notional plus this coupon plus the memory on `payment_date`). `coupon_trigger` present: `perf >= trigger` earns `coupon` plus the memory, paid on `payment_date` or held (`pay_only_on_call`). Both present (Phoenix with a call): the coupon test runs first. Neither: an accrual-only event, `coupon` joins the memory, nothing is observed or paid (`coupon_rule.memory` must be true, `payment_date` absent). `payment_date` is required iff a trigger is present and must be on or after the observation date; `coupon` is required with `coupon_trigger` and on accrual-only events. The final event must carry a trigger, unless it is marked `is_final: true`: a maturity-only observation where only the capital protection block (and `upside`) is tested, with no coupon test and no call test (the memory is not paid there); `coupon`, `coupon_trigger` and `autocall_trigger` must then be absent, `payment_date` is required and must equal `maturity_payment_date`, and the event must be the last one. A final observation that also tests a coupon or a call (Santander's 80 % hurdle, BNP's 100 % call) keeps its trigger; `is_final` is for a final date that only decides the redemption (the Scotia note). |
| `coupon_rule` | `memory` (a missed coupon is added to a memory paid with the next coupon; the memory is a sum of amounts) and `pay_only_on_call` (true = Athena / snowball: earned coupons are held until a call or the final event; false = Phoenix: paid on their `payment_date`). Both presence-required. |
| `capital` | `barrier` in `(0, 1]`, `monitoring` (`European`: tested on the final observation; `DailyClose`: breached when the basket performance is below the barrier on any simulated close), `put_strike` (default 1), `participation` (default 1); when breached the redemption is `1 - participation x max(put_strike - perf_final, 0)`. `knocked_in` is presence-required with `DailyClose` when an event is on or before the valuation date, absent otherwise. |
| `upside` | Optional: `participation x max(perf_final - strike, 0)`, capped at `cap` when present, added to the redemption when the note is not called. |
| `maturity_payment_date` | Payment date of the redemption when the note is not called; on or after the final observation. Required. |
| `discounting_curve`, `funding_spread_bp` | The note-currency risk-free curve (the drift of every note-currency underlying) and a flat continuously compounded zero spread added on top of it for discounting the cash flows (default 0). |
| `funding_curve` | Optional (since 0.18.0): a note-currency curve in `pricing.rates.curves` the cash flows are discounted on instead, read by date like the others, while the underlyings keep drifting on `discounting_curve`: a term structure of the issuer's funding in place of the flat spread. `funding_spread_bp` must then be 0 or absent (`400` naming both); an unknown id is a `404`. Absent: discounting on `discounting_curve` plus `funding_spread_bp`, as before. |
| `correlation_id` | A `CorrelationMatrixSpec` whose labels are exactly the basket's ids. Required with two or more underlyings; must be absent with one (a 1 x 1 unit matrix is used). |
| `correlation_markup` | Optional, finite, in `[-1, 1]`; must be absent with a single underlying. A uniform additive shift of every off-diagonal entry of the matrix before pricing (the desk's correlation mark-up or stress): `rho + correlation_markup` clipped to `[-1, 1]`; when the shifted matrix is not positive semi-definite it is repaired exactly as the Greeks' bump is (eigenvalue clipping, rescaled to unit diagonal) and `terms.correlation_markup_repaired` says so. The simulation, the correlation-limit checks and the Greeks' correlation bump all start from the marked-up matrix. `terms` echoes the mark-up; the `market` diagnostic shows the matrix as supplied (`correlation_base`), the mark-up and the matrix used (`correlation`). |
| `monte_carlo` | `paths` (presence-required, even with `antithetic`), `seed` (default 42; `> 0` with Sobol and SobolScrambled), `sequence` (`Sobol` default, `PseudoRandom`, or `SobolScrambled` with `scrambles`, see "Random numbers" under "Pricing conventions"), `scrambles` (required with `SobolScrambled`, `>= 2`, `paths` a multiple of `scrambles`, of `2 x scrambles` with `antithetic`; must be absent otherwise), `antithetic` (default true), `brownian_bridge` (default true; must be false with `PseudoRandom`), `steps_per_year` (required with a surface vol or a `DailyClose` barrier, must be absent otherwise), `local_vol_floor` (optional, `> 0`, only with a surface vol: the local vol simulated is `max(Dupire, floor)` and a read QuantLib would refuse takes the floor instead of a 400; see "Local vol floor"). |

Top-level: `greeks` (see "Greeks") and `diagnostics` (`market`,
`decomposition`, `checks`, `distribution`, `timing`, each false by default,
`sample_paths`, at most 100, only with `distribution` — see "Diagnostics").
Repricing listed quotes through the Monte Carlo of a surface is
`/validate-vol-surface` (`checks.simulation`, see "Validating a surface");
since 0.16.7 the note carries no `vanilla_repricing` diagnostic.

### The two factsheets in short

Both IDAD notes are worst-of autocalls on SMI / SPX / SX5E / NKY in USD, so
three underlyings carry a `quanto` block. BNP XS2741509801: 7 % per
half-year snowball coupon, first observation at 12 months, so one
accrual-only event (`{observation_date, coupon: 0.07}`) precedes eleven dated
events with `autocall_trigger: 1.0` (the coupon test is the call test), 60 %
European barrier, `coupon_rule = {memory: true, pay_only_on_call: true}`.
Santander XS3109492564: 2.5 % per quarter, three accrual-only events then
twenty quarterly 100 % autocalls and a final event with `coupon_trigger: 0.8`
and no `autocall_trigger` (the 80 % low hurdle: at the final observation a
call and a coupon-plus-redemption pay the same amounts on the same date), 60 %
European barrier. A reverse convertible is `coupon_trigger: 0.0` on every
event and no `autocall_trigger`; a step-down is a per-event trigger; a
Phoenix is `pay_only_on_call: false`; a geared put is `participation > 1`.
The Scotia note (`scotia_autocallable_trigger_ndx_rty_us06419jme72.json`)
has one 100 % call with a 14.75 % premium and a final date that only tests
the 75 % trigger and the 250 % upside: its last event is `{observation_date,
payment_date, is_final: true}`, no coupon and no trigger.

### Response

One row per note, in request order.

| Field | Meaning |
| --- | --- |
| `npv`, `npv_pct_of_notional`, `standard_error` | The price in the note currency, as a percentage of the notional, and its Monte Carlo standard error (absent when nothing was simulated; with `SobolScrambled` the standard error of the replicate means, a real error estimate; with `Sobol` an indication only). |
| `paths`, `seed`, `status` | Paths simulated (0 for a `Called` / `Matured` note), the seed, `Alive` / `Called` / `Matured`. |
| `legs` | `bond_redemption`, `coupons`, `capital_loss` (`<= 0`), each `{pv, standard_error}`; the three sum to `npv`. `upside` is in `bond_redemption`. |
| `event_probabilities[]` | Per simulated event: `p_call` (present iff `autocall_trigger`), `p_coupon` (present iff a coupon test), both "alive at this event and the test holds". |
| `p_barrier_breach`, `expected_life_years` | Breach probability; `E[t]` of the call (or the final observation), Actual/365 (Fixed) from the valuation date. |
| `terms` | Every booked field as understood, defaults filled, each event flagged `accrual_only` / `final` (the last event) / `is_final` (the request's maturity-only marker) / `resolved_from_history`. Check it before trusting the price. |
| `seasoning` | How the past was resolved: per past event the levels, performances, basket performance, call and coupon outcomes, coupon paid, memory after; `memory_carried` into the simulation; `next_event_index`; for a decided note `known_payment_date` and `known_payment`. |
| `model` | Per underlying `vol_shape`, `local_vol`, `quanto_drift` (rate units, at the first observation, `sigma_S` the Black vol at `initial_level`: the drift applied for a constant or term vol, an indication for a local-vol underlying, whose quanto drift follows the path); `observation_dates_only`, `time_steps`, `time_grid`, `sequence_dimension`. |
| `greeks` | The bump-and-reprice sensitivities below, present iff `greeks` was in the request. |
| `market`, `decomposition`, `checks`, `distribution`, `timing` | The diagnostic blocks below, each present iff its flag was set and something was simulated. |

### Diagnostics

Every block is computed from the same paths as the price, so the parts add
up to the headline. The definitions below
are the contract (they are also the doc comments of
`flatbuffers/fbs/structured_note_response.fbs`).

`market` (deterministic, no simulation): `observation_dates` (the simulated
dated events); per underlying `spot`, `forwards[]` = `spot x D_div(t) /
D_note(t)` with `D_div` the dividend curve (for a quanto underlying the
`QuantoTermStructure` with `sigma_S` at `initial_level`, so the quanto drift
is in the forward: the simulated one for a constant or term vol, an
indication for a local-vol underlying) and `D_note` the discounting curve
without the funding spread, at
the grid time `t`; `implied_dividend_yields[]` and `implied_rates[]`, the
continuously compounded rates `-ln(D(t_j) / D(t_{j-1})) / (t_j - t_{j-1})`
of the underlying's own dividend curve and of its own currency's rate curve
between consecutive observation dates (the first from the valuation date);
`atm_vols[]` = the Black vol to each observation date at that date's
forward; `barrier_vols[]` = the Black vol at `capital.barrier x
initial_level`, equal to `atm_vols` unless the vol is a strike x expiry
surface; `quanto_drift_bp` = `-rho x sigma_S x sigma_FX x 1e4` with `rho`
the quanto block's `fx_underlying_correlation` as given and the vols to the
final simulated observation date (`sigma_S` at `initial_level`, `sigma_FX`
at the FX spot). `payment_dates` = the simulated events' payment
dates followed by `maturity_payment_date` when it differs, with
`discount_factors` (plain curve) and `discount_factors_with_funding` (the
discount factors the cash flows use: with the funding spread, or on
`funding_curve` when given).
`correlation_labels` / `correlation` = the matrix as used, row-major, in the
note's underlying order (`[1]` for a single underlying; the supplied matrix
is never repaired: one that is not positive semi-definite is a `400` at
parse). With a `correlation_markup`, `correlation` is the shifted (and, when
needed, repaired) matrix the simulation ran on, `correlation_base` the
matrix as supplied and `correlation_markup` the shift; both absent
otherwise.

`decomposition`: per simulated dated event `p_call` / `p_coupon` (the values
of `event_probabilities`), `pv_coupons` (PV of the coupons paid on that
event's payment date, memory included) and `pv_redemption` (PV of the
notional returned there on a call, or of the redemption before any loss,
upside included, on `maturity_payment_date` for the final event);
`sum(pv_coupons) = legs.coupons.pv` and `sum(pv_redemption) =
legs.bond_redemption.pv`, less any flow the past already fixed (those are in
`seasoning`). `p_survive_to_maturity` (`= 1 - sum(p_call)`), `p_breach`,
`expected_life_years`, and `expected_loss_given_breach` = `E[loss x
1{breach}] / p_breach` with `loss = participation x max(put_strike -
perf_final, 0)`, undiscounted, a positive fraction of the notional, absent
when no path breached. Bucket standard errors are on `legs`.

`checks`: `running_means[]` = the NPV estimate and its standard error after
1/4, 1/2, 3/4 and all of the samples in simulation order (`paths` = samples,
or 2 x samples with antithetic; a fraction is omitted when its sample count
would be 0 or repeat the previous one); `deterministic_forward_npv` = the
payoff walked once along the forward path (every underlying at its `market`
forward on every grid point, zero volatility, the same state machine, no
random numbers; at zero vol the Monte Carlo price equals it);
`correlation_one_npv` / `correlation_zero_npv` with their standard errors =
two extra runs on the same stream, paths, seed and grid with every
off-diagonal correlation forced to 1 (QuantLib's `StochasticProcessArray`
takes the spectral pseudo-square-root, so the rank-one matrix needs no
tweak) and to 0 (the identity); a worst-of structure is short correlation,
so `correlation_one_npv >= npv >= correlation_zero_npv` up to Monte Carlo
noise; with a single underlying both are the headline and no extra run is
made. `bond_only_npv` = `notional x DF_funding(maturity_payment_date)`.

`distribution` (over the individual simulated paths, each path of an
antithetic pair on its own; the pairs are averaged for the price statistics
only): `basket_performance_quantiles[]` per simulated observation date, the
5 / 25 / 50 / 75 / 95 % quantiles of the basket performance
(`performance_rule` applied, recorded whether or not the note is still alive
on that path), quantile = linear interpolation between order statistics, `h
= (n - 1) p`, `q = x[floor(h)] + (h - floor(h)) (x[floor(h) + 1] -
x[floor(h)])` on the ascending values (R / NumPy default); `payout_q05` ..
`payout_q95` of the undiscounted total payout per path as a fraction of the
notional (every coupon and redemption paid after the valuation date, loss
and upside included, plus any flow the past already fixed, the same on every
path); `payout_histogram[]` = 20 bins of equal width between the smallest
and the largest payout, `lower_k = min + k (max - min) / 20`, lower edge
inclusive, upper exclusive except the last, counts summing to `paths` (all
bins have zero width and every path is in the first one when every path pays
the same); `sample_paths[]` = the first `sample_paths` paths in simulation
order (path, its antithetic, next path, ...): `basket_performances[]` per
observation date, `payout`, `payout_pv` (discounted on the funding curve;
its average over the paths is `npv / notional`), `called_on` (absent when
the path reached the final event), `breached`. Raw underlying levels are
never returned.

The acceptance check of the quotes -> surface -> simulation chain (every
usable quote priced on the simulated paths of the surface's local vol) is
`/validate-vol-surface` with `checks.simulation` (see "Validating a
surface"): the same path engine, process and local vol as the note, one
asset. It was the note's `diagnostics.vanilla_repricing` up to 0.16.6.

`timing`: wall-clock milliseconds per stage: `market_build` (curves, quanto
curves, grid, processes), `simulation` (path generation and payoff walk
together: the path engine hands each path to the walk as it is generated,
the two are not separable), `deterministic_forward`, `correlation_one`,
`correlation_zero` (only when run), `diagnostics` (sorting and summarising
the per-path records);
`total_milliseconds` covers the whole note.

### Greeks

`greeks` in the request (`{}` for the defaults, or any of `spot_bump`,
`vol_bump`, `correlation_bump`, `funding_bump_bp`, `rate_bump_bp`, each
finite and `> 0`) turns on bump-and-reprice sensitivities. Every bumped run
is a full simulation on **common random numbers**: the same seed, paths,
grid and random sequence as the price, so the per-path difference between
the bumped and the base run is what is averaged, and its standard error is
small even where the price's is not. Cost: `1 + 2N + N + 3` simulations for
`N` underlyings (`1 + 2 + 1 + 2` for a single underlying, which has no
correlation sensitivity): the BNP note (4 underlyings) is 16 runs, about
21 s of engine time at 65 536 Sobol paths against 1.5 s for the plain
price. The JSON gateway's RPC deadline is 10 s by default
(`QUANTRA_GATEWAY_DEADLINE_MS`) and a deployment adds its own
(`QUANTRA_REQUEST_BUDGET_MS`, the proxy's cap; the engine checks the budget
before every extra run and returns `504` when it has expired; see
"Which limit binds" in `configuration.md`), so size the paths of a Greeks
request to the deadline or raise it: the BNP
Greeks example uses 16 384 paths (about 6 s through the gateway). Every
sensitivity is in the note currency,
scaled to the unit move, and carries `<name>_standard_error`, the Monte
Carlo standard error of the per-sample difference (the path engine's
estimator on the differences, not a difference of two standard errors). A
`greeks` block on a note whose past already decided it (`Called` /
`Matured`) is a `400`: there is nothing to bump. The bump sizes used are
echoed in the block.

| Field | Definition |
| --- | --- |
| `underlyings[].delta` | NPV change per +1 % of the spot: central difference, the spot quote bumped to `spot x (1 +/- spot_bump)`, `(V+ - V-) / (2 spot_bump) x 0.01`. Only the spot moves: the initial level (strike fixing), the dividend curve and the volatility stay (sticky strike for a surface, whose local vol is unchanged in absolute strike). |
| `underlyings[].gamma` | Change of `delta` per +1 % of the spot: `(V+ - 2 V0 + V-) / spot_bump^2 x 0.01^2`. |
| `underlyings[].vega` | NPV change per +1 vol point: the underlying's Black volatility rebuilt with every value shifted by `+vol_bump` (the constant, every node of a term vol, every entry of a strike x expiry surface, from which the Dupire local vol is re-derived), `(V(sigma + vol_bump) - V0) / vol_bump x 0.01`. For a quanto underlying the shifted vol also enters the quanto drift `-rho sigma_S sigma_FX` (for a local-vol underlying through the re-derived local vol along the path). |
| `correlation_sensitivity` | NPV change per +0.01 on every off-diagonal correlation: every entry shifted by `+correlation_bump` and clipped to `[-1, 1]`, `(V(rho + bump) - V0) / correlation_bump x 0.01`. Absent for a single underlying. A worst-of structure is long correlation (its coupons and calls become likelier, its put cheaper), so it is normally positive. With a `correlation_markup` the bump is applied on top of the marked-up matrix. |
| `correlation_bump_repaired`, `correlation_bumped` | When the bumped matrix is not positive semi-definite (smallest eigenvalue below `-1e-10`) it is repaired before the run: `V diag(max(lambda, 0)) V^T` (`SymmetricSchurDecomposition`), rescaled to unit diagonal; the flag says so and `correlation_bumped` is the matrix actually used (row-major, underlying order, after clipping and any repair). A 2 x 2 matrix never needs the repair; a singular 3 x 3 one bumped uniformly does. Absent / `false` for a single underlying. |
| `funding_dv01` | NPV change per +1 bp of funding spread: `funding_spread_bp + funding_bump_bp` on the discounting only (the processes still drift on the plain curve), `(V(s + bump) - V0) / funding_bump_bp`; with a `funding_curve`, a zero spread of `+funding_bump_bp` on that curve. Negative for any note that pays. |
| `rho` | NPV change per +1 bp parallel move of `discounting_curve`: a continuously compounded zero spread of `+rate_bump_bp` (`ZeroSpreadedTermStructure`, Actual/365 (Fixed)) on the note curve, used both as the processes' risk-free curve and under the funding spread for discounting, `(V(r + bump) - V0) / rate_bump_bp`. A note-currency underlying's forward rises with it; a quanto underlying's drift `r_local - q - rho sigma_S sigma_FX` does not move (its quanto curve is rebuilt on the shifted note curve, which cancels), so for a quanto basket `rho` is mostly the discounting. With a `funding_curve` the discounting stays on it and `rho` is the drift only. A quanto underlying on a surface (local vol) runs on its own curves and does not move either. |

Each bumped run adds a `timing` stage when `timing` is on:
`greek_spot_up_<id>`, `greek_spot_down_<id>`, `greek_vol_<id>` per
underlying, `greek_correlation` (two or more underlyings), `greek_funding`,
`greek_rate`, after the diagnostic stages.

The Python reference reproduces every bumped market from the request JSON
exactly as the engine rebuilds it and forms the same per-sample
differences on the same stream, so the gate compares every Greek, its
standard error and the bumped matrix to the print precision (12 decimals),
the surface-vol case included (the bumped surface is rebuilt on both sides,
there is no adapter around the original object).

### Pricing conventions

- Model: per underlying a `GeneralizedBlackScholesProcess(spot, dividend',
  r_note, vol)` where `r_note` is `discounting_curve` without the funding
  spread and `dividend'` is the underlying's dividend curve, or for a quanto
  underlying with a constant or term vol the `QuantoTermStructure(dividend,
  riskFree = r_note, foreign = quanto.discounting_curve, sigma_S at
  initial_level, sigma_FX at the FX spot, rho)`, so the drift is `r_local -
  q - rho sigma_S sigma_FX`. A quanto underlying on a strike-dependent vol
  (since 0.18.0) is simulated on its own curves, `r_local` =
  `quanto.discounting_curve` and its dividend curve `q`: its Dupire local
  vol is derived on them (the measure the surface was built in, the one
  `/validate-vol-surface` checks with `discounting_curve` = that curve),
  and its log-Euler drift is `r_local(t) - q(t) - rho sigma_loc(t, S_t)
  sigma_FX(t) - sigma_loc(t, S_t)^2 / 2`, the quanto term read at the
  simulated level on every step; `r_local` and `q` are the continuous
  forward rates over `[t, t + 1e-4]` (QuantLib's own drift reads) and
  `sigma_FX(t)` is the FX vol's forward vol over the same interval (the FX
  vol is a term structure, no FX smile). Up to 0.17.6 the local vol of such
  an underlying was derived on the note curve and the quanto-adjusted
  dividend, and its quanto drift was the deterministic one read at
  `initial_level`. `rho` is
  `quanto.fx_underlying_correlation`, used as given: the correlation between
  the underlying's returns and the returns of the FX rate quoted as
  note-currency units per one unit of the underlying's currency (USD per CHF
  for a CHF index in a USD note). Positive `rho` lowers the drift. A
  correlation measured against the inverse quote (CHF per USD) goes in with
  its sign flipped. The FX spot may quote the pair either way and is used as
  quoted, never inverted: it is only the level the FX vol is read at, and
  that vol is constant or term (no smile, the same for either quote), so
  neither its value nor its direction moves the price. The processes are
  correlated by the `StochasticProcessArray` (spectral pseudo-square-root).
- Local vol: a strike-dependent vol — a strike x expiry `BlackVolSpec`
  (`SmileCube3D`, `SurfaceFromPrices`), an `SviVolSpec` or an
  `SsviVolSpec` — is simulated as Dupire local vol (QuantLib
  `LocalVolSurface`: finite differences of the Black variance in
  log-strike and time; for an `SsviVolSpec` the closed-form local variance
  of its slices instead) with log-Euler steps on the `steps_per_year`
  grid. A grid is read with its `surface_interpolator`
  (`CubicStrikeLinearTime` when absent,
  `CubicStrikeLinearTimeForwardMoneyness` on the grids
  `/calibrate-vol-surface` returns, `Bilinear` or `Bicubic`
  on request; see
  "Volatility surface from option quotes" > "The payloads") with
  CONSTANT strike extrapolation on both sides (a strike beyond the grid
  reads the edge strike's vol; the same object the equity option pricer
  reads) and, beyond the last expiry, a flat implied vol (the last
  expiry's total variance scaled linearly in time); the local vol is read
  at the simulated level clamped to the interior of the strike grid
  (`[min strike x e^0.001, max strike x e^-0.001]`, wider than the
  finite-difference stencil), so a path beyond the quoted strikes evolves
  with the edge strike's local vol and the stencil never straddles the
  extrapolation kink (where constant extrapolation would make the total
  variance concave and the local variance negative). An SVI payload is
  global in strike: no edge, the clamp is a no-op, unless its slices
  carry `strike_min` / `strike_max`: the clamp then uses `[min strike_min,
  max strike_max]` over the slices (a slice without one leaves that side
  open), because a raw SVI wing beyond the quotes can carry butterfly
  arbitrage; with `local_vol_strike_range: PerExpiry` (what
  `/calibrate-vol-surface` returns since 0.16.5) the clamp at time `t` is
  the `[strike_min, strike_max]` of the first slice whose expiry is at or
  after `t` (the last slice's beyond; at the time read: `T_last − 0.001`
  with `FlatLocalVol`) — between two expiries the later one's, the range
  over which `/calibrate-vol-surface` orders both slices — intersected,
  within 2e-4 years of an expiry, with the range of the interval on the
  other side: a read there evaluates both intervals inside its time
  stencil, so a step landing exactly on an expiry never reads the next
  slice beyond the next range (since 0.16.9; before, the earlier range
  alone was used there, and where it reached further than the next one
  the stencil read the next slice on its unchecked wing). Disjoint ranges
  fall back to the first one. A grid may carry the same per
  expiry (`local_vol_strike_min` / `local_vol_strike_max`, one entry per
  expiry, inside its strikes, read by the same rule; absent = the grid's
  edges at every time). An `SsviVolSpec` carries no range unless the
  caller adds one (the eSSVI formula is valid at every strike).
  The Black vol is never clamped (vanilla options read the SVI formula at
  every strike).
  Beyond the last expiry, `local_vol_time_extrapolation` on the vol spec
  decides: `FlatImpliedVol`, the local vol of the flat implied
  vol extension, which on a skew is not arbitrage-free at long horizons
  (with `w = v(k) t` Durrleman's `−w′²/16` term grows like `t²`: a note
  maturing years after the last expiry is a 400 "negative local vol^2");
  `FlatLocalVol` (also when the field is absent on a grid or an
  `SviVolSpec`), the local vol is held time-homogeneous, read at
  `min(t, T_last − 0.001)` years (`T_last` the last expiry's year fraction in
  the surface's day counter; the margin keeps QuantLib's
  `LocalVolSurface` time stencil, `t ± min(1e-4, t/2)`, inside the quoted
  expiries) at the simulated level. Before `T_last − 0.001` both are the
  same, bit for bit. `/calibrate-vol-surface` returns `FlatLocalVol`; an
  `SsviVolSpec` without the field keeps the model's own continuation (see
  "The payloads").
  Local vol floor: with `monte_carlo.local_vol_floor` the local vol is
  computed with QuantLib's `LocalVolSurface::localVolImpl` formula step by
  step (same reads, same arithmetic: bit-identical where no floor binds),
  the simulation uses `max(local vol, floor)`, and a read QuantLib would
  refuse ("decreasing variance", "negative local vol^2") takes the floor.
  `model.underlyings[]` reports `local_vol_floor`, `local_vol_reads` (the
  priced simulation's), `local_vol_floored_fraction` and
  `local_vol_refusals_floored`. A floored fraction above about 1e-3 means
  the surface is not usable for the note: recalibrate it (the 0.16.4 SPX
  surfaces that were refused price with a 5 % floor at floored fractions of
  1e-3 to 3e-2; the 0.16.5 calibration of the same sheet prices without a
  floor). One local-vol object
  per distinct (vol, spot, dividend, discount) market is shared by every
  process array of the request. A `Bilinear` grid (only when asked for)
  is the documented limit: between two grid strikes its variance is linear, so the smile's
  curvature (the `d2w/dk2` term of Dupire's formula) is zero inside every
  cell and sits in a spike at each node that the paths never meet; the
  simulated distribution is that of a surface without curvature and the
  Monte Carlo repricing of `/validate-vol-surface` shows it (2 to 3 vol points high at one
  year on the synthetic SVI surfaces). `CubicStrikeLinearTime` and the SVI
  payload keep the curvature and reprice the quotes from two months on the mean vol error per expiry is within 0.12 vol points at 65 536 paths and every option with a mid of at least 0.25 % of the spot is within 3.5 standard errors of its bid/ask; the note prices 951.9 ± 6.2 instead of 939.6 ± 7.1 at 2048 paths, both with `local_vol_time_extrapolation: FlatImpliedVol` — the lost convexity was worth 12 per 1,000.
- Time axis: Actual/365 (Fixed) years from the valuation date. Every curve
  (the note curve, the dividend curves, a quanto underlying's own curve) is
  read by date on that axis, whatever its `day_counter` and
  `reference_date`: the discount factor at time `t` is the curve's at the
  date `t x 365` days after the valuation date (a fraction of a day
  interpolates the curve's own time between the two dates). Every vol the
  note reads (the underlyings' and a quanto FX vol) must have `day_counter`
  `Actual365Fixed` and `reference_date` equal to `as_of_date`; any other is
  a `400` naming the vol and the field.
- Grid: Actual/365 (Fixed) years from the valuation date to every future
  dated observation (accrual-only events are not observed); with
  `steps_per_year` each interval is split into `ceil(length x
  steps_per_year)` equal log-Euler steps; without it the steps are the
  exact lognormal ones. A `DailyClose` barrier is tested on the simulated
  closes only, with no continuity correction (the barrier is discrete by
  contract); set `steps_per_year` to the trading days per year.
- Random numbers: `Sobol` + `brownian_bridge` = `SobolBrownianBridgeRsg`
  (Diagonal ordering, JoeKuoD7 direction integers); `Sobol` without the
  bridge = `SobolRsg` with JoeKuoD7 through the inverse normal;
  `PseudoRandom` = Mersenne Twister. `SobolScrambled` (since 0.18.0):
  `scrambles` independent Owen scrambles of the same Sobol points
  (QuantLib `Burley2020SobolBrownianBridgeRsg` with the bridge,
  `Burley2020SobolRsg` through the inverse normal without), replicate `r`
  scrambled with seed `splitmix64(splitmix64(seed) + r) mod 2^32`, each
  pricing `paths / scrambles` paths from the start of its sequence. The
  dimension is `underlyings x steps`, consumed time-major; the antithetic
  path negates every draw and the pair is one sample of the standard error.
  The JoeKuoD7 table holds 1,900 dimensions: beyond them QuantLib draws the
  direction integers at random from `seed` (the only place a Sobol `seed`
  changes the stream), up to 21,200 dimensions; a `Sobol` or
  `SobolScrambled` note needing more is a `400` naming `monte_carlo`. The
  Python reference (`tests/contract/ql_reference.py`) reproduces the
  stream, so the gate compares the two to the print precision.
- Discounting: every cash flow at its payment date on
  `ZeroSpreadedTermStructure(discounting_curve, funding_spread_bp / 1e4,
  Continuous, Annual, Actual/365 (Fixed))`, or on `funding_curve` when
  given; the processes drift on the plain `discounting_curve`.
- Seasoning: events on or before the valuation date are resolved from
  `historical_levels` through the same walk; a note the past already decided
  is not simulated (`npv` = the known payment discounted when it is still
  ahead, 0 otherwise, `paths = 0`). A past Phoenix coupon paid after the
  valuation date is added to an `Alive` note's NPV with zero standard error.
- Standard errors are the sample standard error of the (antithetic)
  estimator; with Sobol it is an indication, not a confidence bound. With
  `SobolScrambled` the sample is the replicate: the price is the mean of
  the `scrambles` replicate means and the standard error their standard
  deviation over `sqrt(scrambles)`, a randomised quasi-Monte Carlo error
  estimate (the running means of `checks` are taken after a quarter, half
  and three quarters of the replicates; the Greeks' standard errors are
  over the replicate differences).
- Discrete dividends: the note simulates on the dividend curve only. A
  `discrete_dividends[]` entry of an underlying's `EquityUnderlyingSpec`
  with an ex-date after the valuation date is a `400` naming the underlying
  and the entry (up to 0.17.6 it was ignored without a word); give the
  dividends through the dividend yield curve. Past ex-dates are accepted
  and change nothing.

### Rejected requests

Each is a `400` naming the field (`notes[<i>].<path>: ...`): an empty
`notes`, `underlyings` or `events`; a missing, non-positive or non-finite
`notional` or `initial_level`; a duplicate `underlying_id`; a missing
`performance_rule`, `coupon_rule.memory` / `pay_only_on_call`,
`capital.barrier` (or outside `(0, 1]`) / `monitoring`, `monte_carlo.paths`;
events not strictly increasing; a final event without a trigger and
without `is_final`; an `is_final` event with a `coupon`, `coupon_trigger`
or `autocall_trigger`, without a `payment_date`, with a `payment_date`
other than `maturity_payment_date`, or that is not the last event; an
accrual-only event with a `payment_date`, without a `coupon` or without
`coupon_rule.memory`; a `coupon_trigger` without a `coupon`; a trigger
without a `payment_date`, or one before the observation date; a negative
trigger, coupon, `put_strike` or `participation`; `maturity_payment_date`
before the final observation; a duplicate `historical_levels` date, a level
after the valuation date, or a past observation without a level; a `quanto`
block on a note-currency underlying or none on a foreign one, its
correlation missing or outside `[-1, 1]`, an FX spot of another pair, an FX
vol that is a surface; an `EquityUnderlyingSpec` without `currency`;
`correlation_id` missing with two or more underlyings or present with one,
or whose labels are not exactly the basket; a `correlation_markup` that is
not finite or outside `[-1, 1]`, or given with a single underlying; a
`DailyClose` barrier or a
surface vol without `steps_per_year`, `steps_per_year` with constant / term
vols and a European barrier, or 0; `knocked_in` missing when required or
present otherwise; odd `paths` with `antithetic`; Sobol or SobolScrambled
`seed` 0; `scrambles` missing, below 2 or given with another sequence, or
`paths` that do not split into them; a Sobol or SobolScrambled run needing
more than 21,200 dimensions (`underlyings x steps`); `funding_curve` with a
non-zero `funding_spread_bp`; a discrete dividend after the valuation date
on an underlying; `brownian_bridge` with `PseudoRandom`; `upside.strike` / `participation`
missing or `cap <= 0`; a surface whose local vol cannot be evaluated along
the paths without `local_vol_floor` (names the vol ids and the remedy: the
surface is not arbitrage-free where the paths went); `local_vol_floor` not
finite or `≤ 0`, or given when no underlying is simulated as local vol; `diagnostics.sample_paths`
above 100, without `distribution`, or above `paths`;
Missing required
strings and tables (`trade_id`, `currency`, `volatility_id`,
`discounting_curve`, `coupon_rule`, `capital`, `maturity_payment_date`,
`monte_carlo`, ...) are rejected by the JSON parser. A `greeks` bump that
is not finite and `> 0` (`PriceStructuredNoteRequest.greeks.<field>`), or
`greeks` on a note whose past already decided it (`notes[<i>]: no Greeks
for a note that is not alive`), is a `400`. An unknown underlying, vol,
curve, FX spot or correlation id is a `404`.

### Known limits

Composite (non-quanto) foreign underlyings are not supported (the FX rate
is not simulated); a term structure of funding goes in `funding_curve`
(the flat `funding_spread_bp` otherwise); there is no FX smile in the
quanto drift (the FX vol is a term structure); best-of / average baskets have
no weights; issuer-callable notes (Longstaff-Schwartz), lookbacks, coupon
floors, FX-settled notes and scripted payoffs are out of scope; paths are
not shared across the notes of one request; the correlation sensitivity is
one uniform off-diagonal bump (no per-pair Greeks); delta and vega are per
underlying (no cross-gammas, no vol-of-vol). The correlation matrix as
supplied is validated (symmetric, unit diagonal, positive semi-definite)
and never repaired; only a matrix the engine shifts itself (the Greeks'
bump, the `correlation_markup`) is repaired, and the response says so. The
mark-up is one uniform shift (no per-pair mark-ups).

## Implied forwards and dividends from option quotes

`POST /calibrate-implied-forwards` reads a sheet of listed European option
quotes for one underlying on the as-of date and returns, per expiry, the
forward the market implies, the discount factor it implies (the index's
funding), the continuous funding spread against the request's discounting
curve, the continuous dividend yield that reproduces the forward, and a fit
report; plus a ready-to-paste dividend curve (`TermStructure`,
`InterpolatedZero`) under the request's `dividend_curve_id`. It is the first
step of the market-data chain for equity pricing (forwards → vol surface →
models): nothing is priced, and the response says what was dropped and why.

### Request

```json
{
  "pricing": {
    "as_of_date": "2026-09-30",
    "quotes": [{"id": "NDX_SPOT", "kind": "Price", "value": 24000.0, "quote_type": "Curve"}],
    "rates": {"curves": [ <discounting curve>, <flat 0 % placeholder dividend curve> ]},
    "equity": {"equity_underlyings": [{"id": "NDX", "currency": "USD",
               "spot_quote_id": "NDX_SPOT", "dividend_yield_curve_id": "<placeholder id>"}]}
  },
  "sheet": {
    "id": "NDX_2026-09-30", "underlying_id": "NDX", "option_style": "European",
    "quotes": [
      {"expiry": "2026-10-16", "strike": 23000.0,
       "call_bid": 1101.0, "call_ask": 1111.0, "put_bid": 91.0, "put_ask": 93.0,
       "call_open_interest": 500.0, "put_open_interest": 800.0}
    ]
  },
  "discounting_curve": "USD_OIS",
  "filter": {"max_relative_spread": 0.05, "min_quotes_per_expiry": 4, "moneyness_window": 0.25},
  "dividend_curve_id": "NDX_DIV_IMPLIED"
}
```

| Field | Meaning |
|---|---|
| `sheet.underlying_id` | `EquityUnderlyingSpec.id`; only its spot quote is read. Its `dividend_yield_curve_id` must resolve (the shared registry requires it) but is not used here: a flat 0 % `InterpolatedZero` curve is the placeholder. |
| `sheet.option_style` | `European` (default). `American` / `Bermudan` → `400`: put-call parity, which the fit rests on, does not hold under early exercise. Index options (NDX, RUT, SPX, SX5E) are European; single stocks are not. |
| `sheet.quotes[]` | One line per expiry × strike: `expiry`, `strike`, `call_bid`, `call_ask`, `put_bid`, `put_ask`, optional `call_volume`, `put_volume`, `call_open_interest`, `put_open_interest`. Prices per unit of underlying. Every scalar is optional on the wire so that an absent value is reported as a dropped line, never read as 0. |
| `discounting_curve` | Curve id in `pricing.rates.curves`; gives `DF_curve(T)` and `r(T)`. |
| `filter` | Optional; the values applied (request or defaults) are echoed in the response. |
| `dividend_curve_id` | Id of the returned curve spec. |

Filter rules, applied per line in this order, each one a dropped line with
that reason: `strike missing or not > 0`; `missing call or put side`;
`non-finite price`; `negative bid or non-positive ask`; `crossed quote
(bid > ask)`; `open interest below min_open_interest` (only when the
threshold is given; a line without open-interest fields is then dropped);
`relative spread above max_relative_spread` ((ask − bid) / mid on each side);
`duplicate strike` (the first line wins). `max_relative_spread` and
`moneyness_window` must be > 0 and `min_quotes_per_expiry` ≥ 2 (`400`
naming the field).

### Method

For European options at one expiry, `C(K) − P(K) = DF · (F − K)`: the mid
call-minus-put is affine in the strike with intercept `a = DF · F` and slope
`b = −DF`. The engine fits that line by weighted least squares over the
surviving strikes of the expiry, with weights
`w = 1 / ((call_ask − call_bid) + (put_ask − put_bid))` (equal weights for the
whole expiry if any pair has a zero total spread), and reads

```
DF_implied = −b
F          = a / DF_implied = −a / b          (the strike where C − P = 0)
```

Two passes: the first over every surviving pair gives a provisional `F1`;
the second over the pairs with `K` in `[F1 (1 − w), F1 (1 + w)]`
(`w = moneyness_window`) gives the reported values; strikes outside the
window are reported as dropped with the window bounds in the reason. An
expiry with fewer than `min_quotes_per_expiry` pairs after either pass, or
whose fitted slope is not negative, is reported as dropped
(`usable: false`, `dropped_reason`), not rejected; when no expiry survives
the request is a `400` listing every expiry's reason.

With `T` the Act/365F year fraction from the as-of date and `DF_curve` the
discounting curve's discount factor at the expiry date:

```
r(T)               = −ln(DF_curve) / T                      (continuous)
q(T)               = r(T) − ln(F / S) / T                   (from F = S e^{(r − q) T})
implied_funding_bp = −ln(DF_implied / DF_curve) / T · 1e4   (> 0: options imply a
                                                             higher funding rate)
fit_residual_rmse  = sqrt(Σ (C − P − a − b K)² / n)         (price units, final pass)
max_abs_residual   = max |C − P − a − b K|
```

The residuals are unweighted, so they read directly against the bid/ask.
The algebra, in the same words, is in
`src/evaluators/implied_forwards_evaluator.h`; the Python reference
`calibrate_implied_forwards_ql` in `tests/contract/ql_reference.py` repeats
it in plain Python and the catalog compares every field.

### Response

```json
{
  "sheet_id": "NDX_2026-09-30", "underlying_id": "NDX", "spot": 24000.0,
  "filter": {"max_relative_spread": 0.05, "min_quotes_per_expiry": 4, "moneyness_window": 0.25},
  "expiries": [
    {"expiry": "2026-10-16", "time": 0.0438, "quotes_used": 21, "quotes_dropped": 4,
     "dropped": [{"expiry": "2026-10-16", "strike": 16800.0,
                  "reason": "outside moneyness window [18025.2, 30042.0] around first-pass forward 24033.6"}],
     "usable": true,
     "forward": 24033.597, "implied_discount_factor": 0.998252, "curve_discount_factor": 0.998252,
     "implied_funding_bp": 0.0, "implied_dividend_yield": 0.008,
     "fit_residual_rmse": 1.2e-12, "max_abs_residual": 3.6e-12},
    {"expiry": "2026-12-18", "time": 0.216, "quotes_used": 0, "quotes_dropped": 1,
     "dropped": [{"expiry": "2026-12-18",
                  "reason": "fewer than min_quotes_per_expiry (4) usable pairs after the quote filters: 3"}],
     "usable": false,
     "dropped_reason": "fewer than min_quotes_per_expiry (4) usable pairs after the quote filters: 3"}
  ],
  "forwards": [{"expiry": "2026-10-16", "time": 0.0438, "forward": 24033.597,
                "implied_dividend_yield": 0.008}],
  "dividend_curve_spec": {
    "id": "NDX_DIV_IMPLIED", "day_counter": "Actual365Fixed", "interpolator": "Linear",
    "bootstrap_trait": "InterpolatedZero", "reference_date": "2026-09-30",
    "points": [
      {"point_type": "ZeroRatePoint", "point": {"date": "2026-09-30", "zero_rate": 0.008,
                                                "compounding": "Continuous", "frequency": "Annual"}},
      {"point_type": "ZeroRatePoint", "point": {"date": "2026-10-16", "zero_rate": 0.008,
                                                "compounding": "Continuous", "frequency": "Annual"}}
    ]
  }
}
```

`expiries` lists every expiry of the sheet in date order; the fit fields
(`forward` onwards) are present iff `usable`, so an absent `forward` always
means "not fitted", never 0. `quotes_used + quotes_dropped` is the number of
lines of that expiry (plus one for the expiry-level entry when the whole
expiry was dropped). `forwards` is the plain table of fitted expiries.

### Using the dividend curve

`dividend_curve_spec` is a complete `TermStructure`: append it to
`pricing.rates.curves` and set the underlying's `dividend_yield_curve_id` to
its id. It has a node at the as-of date carrying the first fitted expiry's
yield (the curve's first node is its reference date, so the short end is
flat) and one node per fitted expiry with `q(T)`, continuous, Act/365F,
linear between nodes. Pricing on the request's discounting curve and this
dividend curve gives `S · DF_div(T) / DF_curve(T) = F` exactly at every
fitted expiry — a call/put pair priced by `/price-equity-option` reproduces
the forward through parity (the contract test checks it). The yields are
"equity repo + dividend": whatever the market forward implies relative to
the chosen discounting curve, which is what pricing should carry; the
`implied_funding_bp` column shows how much of it is funding rather than
dividends. Between fitted expiries the curve interpolates the zero yield;
beyond the last one it is flat.

### Rejected requests

| Request | Status |
|---|---|
| `sheet.option_style` not `European` | `400` naming `option_style` |
| `sheet.quotes` empty, a quote without `expiry`, a malformed date | `400` |
| `filter.max_relative_spread` ≤ 0, `filter.moneyness_window` ≤ 0, `filter.min_quotes_per_expiry` < 2 | `400` naming the field |
| `discounting_curve` or `sheet.underlying_id` not in `pricing` | `404` |
| no expiry survives the filters and the minimum-pairs rule | `400` listing every expiry's reason |

### Data

The repository carries one quote sheet, synthetic and labelled so:
`examples/data/implied_forwards/synthetic_ndx_like_2026-09-30.json`,
generated by `tests/tools/make_synthetic_quote_sheet.py` from a stated spot,
zero curve, dividend yield per expiry and Black smile (its README has the
numbers). Vendor files (Cboe DataShop "Option EOD Summary") are converted
with `tools/option_quotes/cboe_eod_to_quote_sheet.py` and are never
committed.

## Volatility surface from option quotes

`POST /calibrate-vol-surface` turns the same `OptionQuoteSheet` into a Black
implied-volatility surface on a strike x expiry grid: the second step of the
chain quotes → forwards → surface → models. It returns a complete
`VolSurfaceSpec` (a `BlackVolSpec` of shape `SmileCube3D`, read with
`surface_interpolator: CubicStrikeLinearTimeForwardMoneyness`, with its
`expiry_forwards` and `spot`) ready to paste into
`pricing.volatility.vol_surfaces`, with `SviPerExpiry` a second spec of
the same surface as its fitted SVI slices (`vol_surface_spec_svi`, an
`SviVolSpec` payload, also ready to paste), the forwards it used, a
per-expiry report of how the surface was built and one flag per returned
payload, `arbitrage_free`: whether its Dupire local vol, read the way a
structured note reads it, evaluates everywhere the scan of
`/validate-vol-surface` reaches. How good the surface is — the fit of every
quote, the full arbitrage checks, the Monte Carlo repricing — is the
separate endpoint `/validate-vol-surface` (see "Validating a surface"),
run on the returned payload with the same sheet. Three methods: eSSVI
slices (`Ssvi`, the default, see "eSSVI slices" below), free of static
arbitrage by construction, returned as an `SsviVolSpec` payload
(`vol_surface_spec_ssvi`) whose local vol a structured note reads in
closed form; one SVI slice per expiry (`SviPerExpiry`), fitted from the
last expiry back so that consecutive slices are ordered in time
(calendar) as well as butterfly-free; and Andreasen-Huge local-vol
interpolation (`AndreasenHuge`; arbitrage-free by construction in its own
model, but the grid it returns does not pass the arbitrage scan on the
example sheets: `arbitrage_free` false).

### Request

```json
{
  "pricing": { "...": "as for /calibrate-implied-forwards: spot quote, discounting curve, EquityUnderlyingSpec" },
  "sheet": { "id": "NDX_2026-09-30", "underlying_id": "NDX", "option_style": "European", "quotes": [ "..." ] },
  "discounting_curve": "USD_OIS",
  "filter": {"max_relative_spread": 0.05, "min_quotes_per_expiry": 4, "moneyness_window": 0.25},
  "forwards": [ "<the expiries array of a /calibrate-implied-forwards response, optional>" ],
  "method": "Ssvi",
  "weighting": "Vega",
  "output_grid": {"strikes_as_moneyness": [0.5, 0.525, "...", 1.5],
                  "expiries": [{"n": 16, "unit": "Days"}, {"n": 51, "unit": "Days"}]},
  "vol_surface_id": "NDX_VOL",
  "svi": {"enforce_butterfly": true, "enforce_calendar": true, "min_forward_vol": 0.01},
  "ssvi": {"max_abs_log_moneyness": 1.0}
}
```

| Field | Meaning |
|---|---|
| `sheet`, `discounting_curve`, `filter` | As for `/calibrate-implied-forwards`; same per-line rules, same reasons. `filter.moneyness_window` concerns the forward fit only: the vol fit uses every line that passes the per-line rules. European exercise only (`400` otherwise). |
| `forwards` | Optional. The `expiries` array of an implied-forwards response pasted as is; only `expiry`, `usable`, `forward` and `implied_discount_factor` are read (non-usable entries skipped). Absent: the same fit is run here with `filter`, and `forwards_source` says `"fitted"` instead of `"request"`. A sheet expiry without a forward is reported unusable. |
| `method` | `Ssvi` (default), `SviPerExpiry` or `AndreasenHuge`. A request without it needs no further field: `ssvi` has its own default. |
| `weighting` | The weight of each used quote's squared vol error in the fit: `Uniform`, `Vega` (default) or `BidAsk`. Same meaning for the three methods (see "Quote weighting" below). The three methods accept the three values. |
| `output_grid.strikes_as_moneyness` | Strikes as multiples of the spot, > 0, strictly increasing, at least 2. Default `0.500, 0.525, …, 1.500` (41 points). The returned surface is keyed by absolute strike (`strike = moneyness x spot`); the spot used is echoed as `spot`. With `AndreasenHuge` only the first and the last value matter: the returned strikes are the model's own finite-difference points within that range and the expiries' regions (see the method). |
| `output_grid.expiries` | Calendar-day periods from `as_of_date` (`{n, unit}`; months and years are added on a NullCalendar, unadjusted). Default: the fitted sheet expiries. `SviPerExpiry` requires each one to be a fitted sheet expiry (`400` otherwise: the slices are not interpolated in time); `AndreasenHuge` and `Ssvi` accept any date up to the last fitted expiry. |
| `vol_surface_id` | Id of the returned spec. |
| `svi.enforce_butterfly`, `svi.enforce_calendar` | `SviPerExpiry` only, default true: fix what the checks find (below) or report only. |
| `ssvi.max_abs_log_moneyness` | `Ssvi` only, default `1.0`: used quotes with `|ln(K / F)|` above it are left out of the fit (dropped with reason `max_abs_log_moneyness`). Finite and `> 0` (`400` otherwise). |
| `svi.min_forward_vol` | `SviPerExpiry` only, default `0.01` (1 % forward vol): the calendar margin between consecutive fitted expiries, `min_forward_vol² (T_i − T_{i−1})` in total variance. `0` = no margin. Finite and `≥ 0` (`400` otherwise). |

### Method

**Implied vols.** Per expiry with forward `F` and implied discount factor
`DF` (from `forwards` or the internal fit), every line that passes the
per-line rules contributes its out-of-the-money side: the call for
`K ≥ F`, the put below. Its mid is inverted with Black-76 on the forward
(`blackFormulaImpliedStdDev(type, K, F, mid, DF)`, `σ = stdDev / √T`, `T`
Act/365F). Dropped with a reason: a mid below the quote resolution
`1e-5 x spot` (0.24 points on a 24,000 index: such a price carries no vol
information, any vol prices inside its bid/ask), a mid outside the Black
bounds (no vol solves). An expiry needs
`max(filter.min_quotes_per_expiry, 5)` used quotes for `SviPerExpiry`
(five parameters) and `filter.min_quotes_per_expiry` for `AndreasenHuge`;
with fewer it is reported unusable. `400` when no expiry is usable.

**Quote weighting (`weighting`).** Per expiry the fit minimises, over the
used quotes,

```
sum_i weight_i (model_vol_i − market_vol_i)²
```

| `weighting` | `weight_i` |
|---|---|
| `Uniform` | 1 |
| `Vega` (default) | The Black vega of the quote at its market vol. |
| `BidAsk` | `1 / spread_i²`, with `spread_i = (ask_i − bid_i) / vega_i`, the bid/ask spread of the quote in vol units. |

Only the ratios between the weights of one expiry matter. With `BidAsk` a
used quote whose ask is not above its bid has no spread: it is left out of
the fit and listed in `dropped` with reason `ask_not_above_bid` (an expiry
left with too few quotes is unusable, as above). A quote without both sides
would take the median spread of its expiry, and an expiry without any
two-sided quote is a `400` naming the expiry; the per-line rules keep
two-sided lines only, so neither occurs on a sheet today. The response
echoes the value used as `weighting`.

What each method does with the weights:

- `SviPerExpiry`: the fit of each slice and its butterfly and calendar
  refits use them.
- `Ssvi`: the search for `(ρ, ψ)` uses them. The quote nearest the money is
  reproduced exactly under every weighting.
- `AndreasenHuge`: the second of its two stages uses them (below). The
  model has one parameter per used quote, so the weights matter only on an
  expiry whose quotes the model cannot match.

**AndreasenHuge.** Every used quote is a calibration instrument (the
out-of-the-money option at its implied vol) of the engine's copy of
QuantLib 1.44's `AndreasenHugeVolatilityInterpl` (interpolation
`CubicSpline`, calibration type `CallPut`, 500 grid points,
Levenberg-Marquardt, the same end criteria), on a risk-free curve
built from the implied discount factors and a dividend curve with
`DF_q(T) = F · DF / S` (both log-linear, Act/365F), so the model's forwards
and discounting are the sheet's. The method calibrates a piecewise local
volatility expiry by expiry to the Black prices of those vols on a one-step
finite-difference scheme (Andreasen & Huge, *Volatility Interpolation*,
2010) and is free of static arbitrage by construction. The calibration
has two stages. The first is QuantLib's own: the fit to the prices, without
weights (the surface of 0.16.10). The second builds a second surface,
expiry by expiry, each expiry started from the first stage's local vols,
and minimises `sum_i weight_i (model_vol_i − market_vol_i)² / sum_i weight_i`
(`weighting`), where `model_vol_i` is the Black vol the surface returns at
the quote. Where the model's price at a quote has no implied vol, the error
of the quote is its price error divided by its vega, the vega floored at
1 % of the expiry's at-the-money vega. The surface returned is the second
stage's when its weighted sum, added over the expiries, is below the first
stage's, otherwise the first stage's: the result is never worse than
QuantLib's calibration in the request's own weighted measure. The two
stages are needed because the weighted sum alone, started from the flat
local vol of the calibration, does not settle on a close fit on every
sheet. On an expiry the model cannot match, the optimiser stops on its
evaluation limit in both stages, and the request takes about 1.5 times as
long as the first stage alone (the gateway deadline is
`QUANTRA_GATEWAY_DEADLINE_MS` in `configuration.md`). The Black vol at every
grid point is the model price inverted. A point is
inverted only where the model's out-of-the-money price is at least
`1e-4 x spot` (the finite-difference price carries noise of about
`1e-7 x spot`, which below that moves the implied vol by more than a tenth
of a vol point and inverts to arbitrary vols where the true price is ~0);
the other points are filled flat from the nearest inverted strike of the
same expiry and counted in `grid_points_filled`. On the flat 20 % synthetic
sheet this keeps every grid vol within 0.1 vol point of 20 %. The returned
strike axis is the model's own: the points of QuantLib's
`Concentrating1dMesher` that `AndreasenHugeVolatilityInterpl` builds (500
points in `ln(K / S)` between 1/8 of the lowest and 8 times the highest
quoted strike, concentrated at the spot) that lie within the output grid's
range and every expiry's region (below), so that the cubic reading of the
grid follows the model between its own nodes instead of re-interpolating
41 samples (`strikes_as_moneyness` echoes them as multiples of the spot).

**SviPerExpiry.** Per usable expiry QuantLib's `SviInterpolation`
(Levenberg-Marquardt on the weighted implied-vol residuals, several
deterministic starts; the parameter transforms keep `b ≥ 0`, `|ρ| < 1`,
`σ > 0`, `a + b σ √(1 − ρ²) ≥ 0`, `b (1 + |ρ|) ≤ 4`) fits the raw SVI
total variance

```
w(k) = a + b (ρ (k − m) + sqrt((k − m)² + σ²)),   k = ln(K / F)
```

QuantLib's fit takes vega weights (`weighting: Vega`) or equal weights
(`Uniform`). It has no other weights, so with `BidAsk` its two fits are the
starting points of the engine's own Levenberg-Marquardt on the
`BidAsk`-weighted residuals, over the same parameter set, and the lower
objective is kept. The butterfly and calendar refits below use the same
weights as the fit. With `Vega` the slices are those of 0.16.10.

Butterfly check: Durrleman's `g(k) = (1 − k w′/(2w))² − (w′²/4)(1/w + 1/4)
+ w″/2` on 201 points covering the output strike range and the regions
(below) of the two expiry pairs the slice belongs to; `min g < 0` is a
violation, and so is a wing
slope `b (1 + |ρ|)` above 2 (Roger Lee's moment bound: beyond it `g` is
negative far out; QuantLib's fit admits up to 4). With `enforce_butterfly`
the five parameters are refitted from the fitted ones by
Levenberg-Marquardt on the same weighted residuals plus a penalty
`100 · max(0, −g(k_j))` per point, with the wing slope held within 2;
`butterfly_action` carries `min g` before and after (`"refit with penalty:
min g -0.41 -> 0.0012"`). Grid vols are `sqrt(w(k) / T)`. The raw SVI wing
beyond the checked range is also scanned out to `k = ±5 σ_ATM √T`; a
negative `g` there is REPORTED only (appended to `butterfly_action`).

**Calendar-consistent fit (`SviPerExpiry`).** Fitted one by one, daily or
weekly expiries cross: on a sheet of 47 SPX expiries 30 of 46 adjacent
fitted pairs crossed somewhere between 55 % and 180 % of the spot although
the quotes themselves are ordered, because an SVI slice beyond its quotes
is an extrapolation of five parameters and short slices fitted
independently disagree there. The slices are therefore fitted from the LAST
expiry back, each held under the slice after it:

- the region of an expiry is where a simulation goes around it: from the
  forward outwards on each side, the log-strike distance that 5 standard
  deviations cover when the vol along the way is the market's implied vol
  (so the steep put wing reaches further than the at-the-money vol would,
  the call wing less far), together with the strikes quoted on both this
  expiry and the one before, within the output grid's range and the widest
  quoted range;
- between expiries `T_{i−1}` and `T_i` the returned surfaces interpolate
  total variance linearly in time at fixed forward moneyness `k` (since
  0.16.10; see "Time interpolation at fixed forward moneyness"), and a
  structured note's Dupire local vol differentiates it in time along the
  forward (QuantLib's `LocalVolSurface` moves the strike with the
  forward), where `k` is fixed; that time derivative is non-negative over
  the whole interval iff, at every moneyness of the region,
  `w_i(k) − w_{i−1}(k) ≥ m`, `m = min_forward_vol² (T_i − T_{i−1})`
  (before 0.16.10, with the fixed-strike reading, two conditions at every
  strike involving the skew times the forward's move were needed, and a
  smile's curvature could still break them between the two ends);
- the condition is checked on 401 log-spaced points over the later
  expiry's region (widened by the forward's move, so every moneyness a
  strike of the region has at a time of the interval is covered); when
  the independently fitted slice (or its butterfly refit) breaks it, it
  is refitted with the butterfly penalty and a calendar penalty on the
  excess together (from its fit and from the next slice lowered by the
  margin, read at the same moneyness and moved to the same strikes, the
  best objective kept; the calendar weight rises tenfold up
  to twice while the excess stays above a tenth of the margin), then
  lowered by whatever excess remains (`a − d`) so that the condition holds
  at every point;
- the report says per expiry whether the refit acted (`calendar_refit`),
  the largest vol change it made over the slice's quoted strikes
  (`calendar_refit_max_vol_shift`) and what was done
  (`calendar_fit_action`); the margins left after the fit are
  `/validate-vol-surface`'s (`svi_slices[].calendar_min_forward_vol`);
- the slices are the last expiry's first: a short slice yields to the next,
  longer one, which is quoted over a wider range (fitted forward, a long
  slice would be lifted above a short slice's extrapolated wing, and the
  lift would carry over to every later expiry).

`enforce_calendar: false` keeps the independent fits and reports only.
Where the calendar binds the outputs differ from 0.16.4: on the 47-expiry
SPX sheet the slices move by up to a few vol points on their least liquid
quotes (short-dated deep out-of-the-money calls quoted at the minimum tick
show an upturn no time-ordered surface can keep).

**Calendar check of the grid (both methods).** At every grid node total
variance is compared with the previous grid row's at the same forward
moneyness (the row read as the surface reads it); a node inside the
expiry's region where `w_i < w_{i−1} + 1e-8` is counted in
`calendar_violations` and, for `SviPerExpiry` with `enforce_calendar`,
clipped to `w_{i−1} + 1e-8` (`calendar_action`, `calendar_max_clip_vol`).
After the calendar-consistent fit this last resort does not fire (it did
not on the 47-expiry SPX sheet); `calendar_action` says so when it does.
Nodes beyond the region (no simulation reaches them at that date) are
reported in `calendar_action`, not clipped, so that each row keeps its
smooth shape. `AndreasenHuge` reports only.

**Ssvi.** The used quotes of every usable expiry (the same out-of-the-money
mids, implied vols, forwards and discount factors as above; an expiry
needs `max(filter.min_quotes_per_expiry, 3)`) are fitted one expiry after
the other in increasing time with an eSSVI slice (Corbetta, Cohort,
Laachir, Martini, "Robust calibration and arbitrage-free interpolation of
SSVI slices", 2019): `w(k) = ½ (θ + ρψk + sqrt(ψ²k² + 2ρψθk + θ²))`,
`k = ln(K / F)`, `θ` the at-the-money total variance, `ψ = θφ`. The used
quote nearest the money is the anchor: `θ` is solved from it so that the
slice reproduces it exactly, and `(ρ, ψ)` minimise the weighted squared
vol errors (`weighting`) under the static-arbitrage conditions —
butterfly `ψ (1 + |ρ|) ≤ 4` and `ψ² (1 + |ρ|) ≤ 4θ`, calendar against the
previous slice `θ` and `ψ` non-decreasing, `|ρψ − ρ_prev ψ_prev| ≤ ψ −
ψ_prev` and `ψ / θ` non-increasing (sufficient, Hendriks-Martini) — each
an interval in `ψ` for a given `ρ` (Brent on `ψ`, `ρ` on a refined grid).
The slices are therefore free of butterfly and calendar arbitrage by
construction, at every strike and every time of the model's own time
interpolation (see `SsviVolSpec` below). When no `(ρ, ψ)` is feasible
against the previous slice (the quotes themselves cross at the money: a
daily expiry quoted below the day before) the anchor's total variance is
raised to the smallest feasible value and `ssvi_anchor_clamped` is set; the
slice then misses its at-the-money quotes by the crossing. Three
parameters per expiry fit a liquid index smile less closely than SVI's
five (expect larger fit errors on `/validate-vol-surface`, mostly in the
short-dated wings): the method trades fit for a surface that is arbitrage
free everywhere and a local vol in closed form. Report per expiry: `ssvi`
(`theta`, `rho`, `psi`), `ssvi_anchor_k`, `ssvi_anchor_total_variance`,
`ssvi_anchor_clamped`; the condition margins, the closed-form check and
its numeric scan are `/validate-vol-surface`'s (`ssvi_slices`,
`ssvi_check`). The grid is sampled from the eSSVI surface, and the slices
come back as `vol_surface_spec_ssvi`.

**Arbitrage flags (`arbitrage_free`, `arbitrage_free_svi`,
`arbitrage_free_ssvi`).** Each returned spec is rebuilt as the
structured-note pricer builds it and its local vol is scanned on the
sheet's forwards with the scan of `/validate-vol-surface`
(`arbitrage.local_vol_check`, see "Validating a surface"; the same
function): the flag is true iff no scan point was refused. When the SVI
payload fails, the expiry pairs and slices of the refused points get a
larger calendar margin (at least 1 % forward vol, x4 per pass) or
butterfly weight (x10) and the slices are refitted from there down, at most
three passes, listed in `svi_local_vol_refit_action` (`"none"` when the
first scan passes). Both specs carry the regions as per-expiry local-vol
strike ranges (`local_vol_strike_min` / `local_vol_strike_max` on the
grid — inside its second and second-to-last strike, where the natural
spline's end condition forces zero curvature, pulled in by the forward's
move over the interval each expiry closes (since 0.16.10: read at fixed
forward moneyness, a row is evaluated at `K F_i / F(t)`) — and
`local_vol_strike_range: PerExpiry` with each slice's `strike_min` /
`strike_max` on the SVI payload, read as described under "Structured
notes" > local vol): a path beyond them reads
the local vol at the edge, so a note never reads where nothing was
checked. The SSVI payload carries no range (since 0.16.9): the eSSVI
formula is valid at every strike and its conditions are checked when it
is read, so its local vol is read unclamped.
On the 47-expiry SPX sheet both SVI specs pass without a refit pass;
`AndreasenHuge` does not (its own fit misses the sheet by 5.7 vol points on
average and its wing fills are flat), so for structured notes use
`SviPerExpiry` or `Ssvi`.

### Response

```json
{
  "sheet_id": "NDX_SYN_SVI_2026-09-30", "underlying_id": "NDX_SYN", "spot": 24000.0,
  "method": "SviPerExpiry", "weighting": "Vega", "forwards_source": "fitted",
  "filter": {"max_relative_spread": 0.05, "min_quotes_per_expiry": 4, "moneyness_window": 0.25},
  "forwards": [{"expiry": "2026-10-16", "time": 0.0438, "forward": 24033.597, "implied_discount_factor": 0.998252}],
  "expiries": [
    {"expiry": "2026-10-16", "time": 0.0438, "usable": true,
     "forward": 24033.597, "implied_discount_factor": 0.998252,
     "quotes_used": 19, "quotes_dropped": 6,
     "dropped": [{"expiry": "2026-10-16", "strike": 16800.0,
                  "reason": "out-of-the-money put mid below 1e-5 of the spot (quote resolution, no vol information)"}],
     "svi": {"a": 0.000591, "b": 0.024078, "sigma": 0.034390, "rho": -0.7, "m": 0.033709},
     "butterfly_action": "none",
     "calendar_refit": false, "calendar_fit_action": "none (under the next slice minus margin on the calendar grid)",
     "calendar_violations": 0, "calendar_action": "none", "grid_points_filled": 0}
  ],
  "strikes_as_moneyness": [0.5, 0.525, "...", 1.5],
  "grid_strikes": [12000.0, 12600.0, "...", 36000.0],
  "grid_expiries": ["2026-10-16", "2026-11-20", "..."],
  "vol_surface_spec": {
    "id": "NDX_SYN_VOL", "payload_type": "BlackVolSpec",
    "payload": {
      "base": {"reference_date": "2026-09-30", "calendar": "NullCalendar",
               "business_day_convention": "Unadjusted", "day_counter": "Actual365Fixed",
               "shape": "SmileCube3D"},
      "expiries": [{"n": 16, "unit": "Days"}, {"n": 51, "unit": "Days"}, "..."],
      "strikes": [12000.0, 12600.0, "..."],
      "surface_vols": {"n_rows": 8, "n_cols": 41, "values": ["row-major by expiry then strike"]},
      "allow_extrapolation": true,
      "surface_interpolator": "CubicStrikeLinearTimeForwardMoneyness",
      "spot": 24000.0, "expiry_forwards": [24033.597, "..."],
      "local_vol_time_extrapolation": "FlatLocalVol",
      "local_vol_strike_min": [20935.6, "..."], "local_vol_strike_max": [27551.1, "..."]
    }
  },
  "vol_surface_spec_svi": {
    "id": "NDX_SYN_VOL", "payload_type": "SviVolSpec",
    "payload": {
      "base": {"reference_date": "2026-09-30", "calendar": "NullCalendar",
               "business_day_convention": "Unadjusted", "day_counter": "Actual365Fixed"},
      "slices": [{"expiry": "2026-10-16", "forward": 24033.597,
                  "a": 0.000591, "b": 0.024078, "sigma": 0.034390, "rho": -0.7, "m": 0.033709,
                  "strike_min": 19200.0, "strike_max": 28800.0}, "..."],
      "time_interpolation": "LinearTotalVarianceForwardMoneyness", "spot": 24000.0,
      "allow_extrapolation": true,
      "local_vol_time_extrapolation": "FlatLocalVol", "local_vol_strike_range": "PerExpiry"
    }
  },
  "arbitrage_free": true, "arbitrage_free_svi": true,
  "svi_local_vol_refit_action": "none"
}
```

`expiries` lists every sheet expiry in date order; `forward` onwards is
present iff `usable`. `svi`, `butterfly_action` and the `calendar_*` fit
fields appear with `SviPerExpiry`, `grid_points_filled` with
`AndreasenHuge`. Up to 0.16.6 the response also carried the fit statistics
(`rmse_vol`, `max_abs_error_vol`, `andreasen_huge_error`,
`vanilla_repricing`), the detailed arbitrage diagnostics (`butterfly_min_g`,
`butterfly_violation`, `calendar_min_margin`, `calendar_min_forward_vol`,
`ssvi_margin_*`, `ssvi_arbitrage`) and the full `local_vol_check*` blocks;
they are `/validate-vol-surface`'s since 0.16.7 (`docs/versioning.md`).
`method` and `weighting` (the quote weighting the fit used) are always
printed (they are optional enums on the response). The
surface's expiries are calendar-day periods on a NullCalendar so that the
pricers' `calendar.advance(reference_date, period, Unadjusted)` lands on
the grid dates exactly. `vol_surface_spec_svi` is present with
`SviPerExpiry` only (one slice per fitted expiry: the forward the slice is
written against, its final `a, b, sigma, rho, m` after the calendar and
butterfly refits, and `strike_min` / `strike_max`, the expiry's region,
read per expiry with `local_vol_strike_range: PerExpiry`; before 0.16.5
the strike range of its used quotes, read as one range, and the slices
were not calendar-ordered).
Both specs set `local_vol_time_extrapolation: FlatLocalVol`, so a
structured note maturing after the last quoted expiry can be priced on
them as returned (see "Structured notes" > local vol); with

`AndreasenHuge` and `Ssvi` it is absent and `vol_surface_spec_svi_note`
says why. `vol_surface_spec_ssvi` (an `SsviVolSpec`: `spot`, one slice per
fitted expiry with its forward, `theta`, `rho` and `psi`; no
`strike_min` / `strike_max`, no `local_vol_strike_range` — unclamped since
0.16.9, before it carried the regions with `PerExpiry` — and no
`local_vol_time_extrapolation`) and `arbitrage_free_ssvi` are present
with `Ssvi` only, `arbitrage_free_svi` and `svi_local_vol_refit_action`
with `SviPerExpiry` only.

### The payloads and how they are read

| Payload | Reading | Use |
|---|---|---|
| `BlackVolSpec` `SmileCube3D` (the grid, `vol_surface_spec`) | `surface_interpolator`: `Bilinear` (on request only — QuantLib `BlackVarianceSurface`, linear in total variance inside every cell, so the smile's curvature is lost between nodes and a Dupire local vol derived from it misprices vanillas by 2 to 3 vol points at a year), `Bicubic` (QuantLib's 2-D spline, a spline in time too through the zero-variance column at t = 0, which distorts the short end; ~15x the cost), `CubicStrikeLinearTime` (per expiry a natural cubic spline of total variance in log-strike — C2, every node reproduced, the curvature kept between nodes — linear in total variance between expiries at fixed strike, constant beyond the first and last strike, flat implied vol beyond the last expiry; two 1-D evaluations per read; the default when the field is absent), `CubicStrikeLinearTimeForwardMoneyness` (what `/calibrate-vol-surface` returns since 0.16.10: the same rows, linear in total variance between expiries at fixed forward moneyness `k = ln(K / F(t))`, each row read at `F_i e^k` — see "Time interpolation at fixed forward moneyness" below; the forward `F(t)` from the optional `expiry_forwards`, one per expiry, ln-linear in time through `spot` and them, or without them from `spot` / `spot_quote_id` and the discount and dividend inputs, `spot D_q / D_r`; `400` naming the fields when neither is given, when both are, or when `expiry_forwards` is given with another interpolator). Optional `local_vol_time_extrapolation` (`FlatLocalVol` when absent, as this endpoint returns; `FlatImpliedVol` on request): how a structured note's local vol continues beyond the last expiry. A grid you supply yourself without these two fields reads `CubicStrikeLinearTime` and `FlatLocalVol`. | Any grid, from this endpoint or elsewhere. |
| `SviVolSpec` (the slices, `vol_surface_spec_svi`) | The raw SVI total variance of each slice, `w(k) = a + b (ρ (k − m) + sqrt((k − m)² + σ²))`, `k = ln(K / forward)`, Black vol `sqrt(w / T)`; linear in total variance between the bracketing slices, at fixed strike with `time_interpolation: LinearTotalVariance` (the default) or at fixed forward moneyness with `LinearTotalVarianceForwardMoneyness` (what `/calibrate-vol-surface` returns since 0.16.10; the forward ln-linear in time through the optional `spot` and the slices' forwards, see below; `spot` with `LinearTotalVariance` is a `400`), `w(T₁, ·) t / T₁` before the first slice and `w(Tₙ, K) t / Tₙ` after the last (flat implied vol on both ends; `allow_extrapolation` gates reading past the last slice). The formula is global in strike: no strike extrapolation exists or is needed for a Black vol read. Optional per slice: `strike_min` / `strike_max`, the quoted strike range (`/calibrate-vol-surface` fills them; `> 0`, `strike_min < strike_max`, else `400`), where a structured note's local vol holds its edge value. Optional `local_vol_time_extrapolation` (`FlatLocalVol` when absent, as `/calibrate-vol-surface` returns; `FlatImpliedVol` on request): how a structured note's local vol continues beyond the last slice. The exact surface the quotes were fitted to, with its exact curvature. `base.shape`, `constant_vol` and `quote_id` must be absent (`400`); slices strictly increasing after `reference_date`, `forward > 0`, `b ≥ 0`, `σ > 0`, `|ρ| < 1`, `a + bσ sqrt(1 − ρ²) ≥ 0` (`400` naming the slice). | Everywhere a Black vol is referenced: `volatility` on an equity option (a European option prices at the Black price of the slice's vol), `underlyings[].volatility_id` on a structured note (strike-dependent: Dupire local vol, `steps_per_year` required; vega bumps shift every vol by the bump — a shifted SVI smile is no SVI slice, so the shift is applied at every read), `/sample-vol-surfaces` `EquityBlack`. |
| `SsviVolSpec` (eSSVI slices, `vol_surface_spec_ssvi`) | `spot` (presence-required, `> 0`) and per slice `expiry`, `forward`, `theta`, `rho`, `psi` (each presence-required, `400` naming it), optional `strike_min` / `strike_max` as on `SviSlice`. Total variance `w(k) = ½ (θ + ρψk + sqrt(ψ²k² + 2ρψθk + θ²))` at `k = ln(K / F_ref(t))`, Black vol `sqrt(w / t)`. In time the parameters, not the variances, are interpolated: `θ`, `ψ` and `ρψ` linear between two slices, the first slice scaled by `t / T₁` before it, `ψ` and `ρ` held and `θ` continuing the last forward variance `(θₙ − θₙ₋₁) / (Tₙ − Tₙ₋₁)` after the last (`θ₁ / T₁` with one slice): arbitrage free at every time given arbitrage-free slices. The reference forward `F_ref` has `ln F_ref` linear in time through `ln spot` at the reference date and `ln forward` at each slice, continuing the last slope beyond, so the payload needs no curve. Defined at every time and strike (no `allow_extrapolation`). The slices must satisfy the conditions of the `Ssvi` method (butterfly per slice, calendar between consecutive slices, the sufficient `ψ / θ` or quadratic condition) and a numeric scan of `g` and `dw/dt` (`400` listing every violation with its slices and amount). `local_vol_time_extrapolation`: absent = the model's own continuation (what `/calibrate-vol-surface` returns); `FlatLocalVol` = held at `T_last − 0.001` as for the other payloads; `FlatImpliedVol` is `400` (the model does not extend its implied vol flat). `base.shape`, `constant_vol` and `quote_id` must be absent (`400`). | Everywhere a Black vol is referenced: `volatility` on an equity option, `/sample-vol-surfaces` `EquityBlack`, `underlyings[].volatility_id` on a structured note (strike-dependent: local vol, `steps_per_year` required). A note reads the closed-form Dupire local variance of the slices, `σ²_loc = (∂w/∂t + ∂w/∂k Δμ) / g(k, k − ln(F_note / F_ref))` with `Δμ` the note's forward drift minus the reference one (a quanto drift, another dividend curve, a bumped spot: sticky strike), no finite differences; the strike edges or per-expiry bands, `FlatLocalVol` and `monte_carlo.local_vol_floor` apply to it as to the others (the floor reads the closed form; a refused point — `g ≤ 0` or a negative numerator — takes the floor). Vega bumps shift every slice's at-the-money vol, `θ' = (sqrt(θ / T) + bump)² T`, `ρ` and `ψ` kept (still eSSVI, re-validated: `400` if the bumped slices admit arbitrage). |

### Using the surface

Validate it first (`/validate-vol-surface`, below), then append
`vol_surface_spec` to `pricing.volatility.vol_surfaces` and reference its
id from the trade: `volatility` on an equity option (the
contract test prices the used quotes this way, inside their bid/ask, next
to the implied dividend curve of `/calibrate-implied-forwards`), or
`underlyings[].volatility_id` on a structured note, where a strike x expiry
surface makes the simulation Dupire local-vol and requires
`monte_carlo.steps_per_year` (see "Structured notes"). Keep the forwards
consistent: price on the discounting curve the quotes were fitted against
and on the dividend curve the implied-forward step returned; otherwise the
surface's strikes sit at other forward moneyness than the market's. Vols
beyond the grid are extrapolated constant in strike (the edge strike's vol,
on both sides; `allow_extrapolation: true` lets a strike or an expiry
beyond the grid be read at all) and flat in implied vol beyond the last
expiry. Under a structured note the surface is simulated as Dupire local
vol; `/validate-vol-surface` with the same sheet (`checks.simulation`) reprices the used
quotes through the paths (see "Validating a surface"). Both
returned payloads pass that check on the Scotia synthetic-surface example
every option beyond the first expiry and the deep wings within the Monte Carlo noise of its bid/ask, the mean vol error per expiry within 0.12 vol points at 65 536 paths; the same grid read `Bilinear` does not (2 to 3 vol points
high at a year: the interpolation loses the smile's curvature), which is
why a grid from this endpoint carries a cubic-in-strike interpolator.

#### Time interpolation at fixed forward moneyness

Between two expiries the grid rows and the SVI slices are interpolated
linearly in total variance. Since 0.16.10 the surfaces this endpoint
returns do it at fixed forward moneyness `k = ln(K / F(t))`:

```
w(t, K) = (1 − λ) w_i(F_i e^k) + λ w_{i+1}(F_{i+1} e^k),   λ = (t − T_i) / (T_{i+1} − T_i)
```

with `F_i = F(T_i)` (the forward of each expiry) and `F(t)` the surface's
own forward: ln F linear in time through the spot at the reference date
and the expiry forwards, the last slope continued beyond the last expiry
(without a spot the first slope is continued back; one expiry and no
spot: a constant). Before the first expiry `w_1(F_1 e^k) t / T_1`, after
the last `w_n(F_n e^k) t / T_n`; at an expiry the row or slice itself. The
strike extrapolation of each row (constant beyond the grid edge) and of
each SVI slice (global) is unchanged.

Why: QuantLib's `LocalVolSurface` differentiates the variance in time
along the forward (its stencil reads the strike `K F(t + dt) / F(t)`). On
a forward line with the surface's own drift `k` is fixed, so the Dupire
numerator between two expiries is `(w_{i+1}(k) − w_i(k)) / (T_{i+1} − T_i)`
at every strike: slices ordered at fixed moneyness can no longer show a
decreasing variance along the forward, which the fixed-strike reading
could (the second-order effect of the forward's move on a curved smile),
and the result no longer depends on whether the note's dividend curve
reproduces the calibration forwards exactly. `/calibrate-vol-surface`
orders the SVI slices at fixed moneyness (`w_{i+1}(k) ≥ w_i(k) + σ_min²
(T_{i+1} − T_i)` on the region) and clips the grid at the same moneyness.

A structured note's Dupire local vol (and the arbitrage scans, which read
through the same code) differentiates such a surface against its forward
reshaped between expiries like the note's own forward: `ln F_read(t) =
ln F(t) + g(t) − ĝ(t)`, `g = ln(D_q / D_r)` on the note's curves and `ĝ` its
ln-linear interpolation through the reference date and the expiries. At an
expiry `F_read = F_i` (the slices are read where they were written); in
between, the moneyness QuantLib's stencil follows is fixed as long as the
note's forwards meet the surface's at the expiries, whatever the shape of
its dividend and discount curves in between. Black vol reads are not
affected.

A request that does not set the new values reads exactly as before.

### Rejected requests

| Request | Status |
|---|---|
| `sheet.option_style` not `European`; a bad `filter` value | `400` naming the field |
| `output_grid.strikes_as_moneyness` not finite, ≤ 0, not strictly increasing or fewer than 2 | `400` |
| `output_grid.expiries` not after `as_of_date`, not increasing, after the last fitted expiry, or (SVI) not a fitted sheet expiry | `400` naming the entry |
| `ssvi.max_abs_log_moneyness` not finite or `≤ 0`; an `Ssvi` expiry left with fewer than 3 used quotes after it | `400` naming the field or the expiry and the exclusions by reason |
| an `SsviVolSpec` with a missing or invalid field, or slices that admit arbitrage | `400` naming the field, or listing every violated condition |
| `forwards` with a usable entry lacking `forward` / `implied_discount_factor`, a non-positive value, a duplicate expiry, or no usable entry at all | `400` |
| no usable expiry (nothing passes the rules, or every forward is missing) | `400` listing every expiry's reason |
| `vol_surface_id` missing | `400` |
| `discounting_curve` or `sheet.underlying_id` not in `pricing` | `404` |
| the Andreasen-Huge or SVI optimizer fails; no arbitrage-free eSSVI slice exists at an expiry | `400` with the message |

### Data

`examples/data/vol_surface/` carries one synthetic SVI sheet as three
requests (one per method, `…_ssvi.json` for `Ssvi`) and an SPX-like sheet
generated from five eSSVI slices (`synthetic_spx_essvi_sheet_…_ssvi.json`,
preset `spx_essvi`), generated by
`tests/tools/make_synthetic_quote_sheet.py --preset svi --endpoint
vol-surface` from a stated SSVI surface (README there). The Scotia note
example `examples/data/structured_note/scotia_…_with_synthetic_surface.json`
shows the pasted result, clearly labelled synthetic. Vendor files are
converted with `tools/option_quotes/cboe_eod_to_quote_sheet.py` and never
committed.

## Validating a surface

`POST /validate-vol-surface` tests an equity volatility surface against a
sheet of listed option quotes. It fits nothing: the surface is whatever sits
in `pricing.volatility.vol_surfaces` under `volatility_id` — a grid
(`BlackVolSpec`, any interpolator), an `SviVolSpec` or `SsviVolSpec`
payload, a constant or term vol, from `/calibrate-vol-surface` or from a
vendor — and it is read exactly as the pricers read it. Three tests, each
switched in `checks`:

- **Fit** (on by default). Does the surface price the quotes? Every usable
  quote is priced with Black-76 at the surface's own vol for its expiry and
  strike, on the expiry's forward and discount factor, and compared with
  its bid and ask.
- **Arbitrage** (on by default). Can a structured note simulate it? The
  surface's Dupire local vol is built through the note pricer's own code
  path (same strike limits, same extension beyond the last expiry) and
  evaluated on a scan of times and strikes around every quoted expiry; a
  point where it cannot be evaluated (total variance decreasing in time,
  negative local variance) is a refusal. An SVI payload adds the slice
  conditions (Durrleman's butterfly function, Lee's wing bound, total
  variance increasing between slices), an SSVI payload its closed-form
  conditions.
- **Simulation** (off by default; needs `simulation`, a `MonteCarloSpec`).
  Do the simulated paths reprice the quotes? Every usable quote is priced
  by Monte Carlo on the local vol of the surface, with the path engine,
  process and local vol a structured note uses, and compared with its
  bid/ask within the Monte Carlo noise.

Time: the three tests measure it in Actual/365 (Fixed) years from
`as_of_date` (the expiry's `time`, the scan's times, the simulation grid).
The discounting and dividend curves are read by date on that axis, whatever
their `day_counter` and `reference_date`, as a structured note reads them.
The surface must have `day_counter` `Actual365Fixed` and `reference_date`
equal to `as_of_date`; any other is a `400` naming the vol and the field.

When to run it: after every calibration, before the surface prices
anything; on a vendor surface before using it; and before a structured
note, with the simulation, at the note's path count and `steps_per_year`.
The flow is two calls:

```
POST /calibrate-vol-surface   -> vol_surface_spec (+ _svi / _ssvi), forwards, arbitrage_free flags
POST /validate-vol-surface    -> the returned spec in pricing, the same sheet (and the forwards pasted)
```

`examples/structured_note_workflow/price_note_from_quotes.py` runs it
between the calibration and the note.

### Request

```json
{
  "pricing": { "...": "curves, spot quote, EquityUnderlyingSpec, volatility.vol_surfaces with the surface" },
  "volatility_id": "NDX_VOL",
  "underlying_id": "NDX",
  "discounting_curve": "USD_TSY",
  "quotes": { "id": "NDX_2026-09-30", "underlying_id": "NDX", "option_style": "European", "quotes": [ "..." ] },
  "filter": {"max_relative_spread": 0.05, "min_quotes_per_expiry": 4},
  "forwards": [ "<optional: the expiries of a /calibrate-implied-forwards response>" ],
  "checks": {"fit": true, "arbitrage": true, "simulation": true, "arbitrage_grid": false},
  "simulation": {"paths": 2048, "seed": 42, "sequence": "Sobol", "steps_per_year": 252},
  "bands": {"moneyness": [0.8, 0.9, 0.95, 1.05, 1.1, 1.2], "maturities": [0.0833, 0.25, 0.5, 1, 2]}
}
```

| Field | Meaning |
|---|---|
| `volatility_id` | The surface under test: an equity Black vol in `pricing.volatility.vol_surfaces`. |
| `underlying_id`, `discounting_curve` | The spot and dividend curve of the `EquityUnderlyingSpec`, and the risk-free curve of its currency: the market a structured note on it simulates in. For an underlying a note pays in another currency (a `quanto` block), give that underlying's own currency curve (the note's `quanto.discounting_curve`): since 0.18.0 the note derives the underlying's local vol on exactly these curves, so the simulation check reprices the vanillas on the local vol the note uses; the quanto drift term the note adds on top (`-rho sigma_loc sigma_FX`) is not part of the check. No currency rule refuses a foreign underlying here. |
| `quotes`, `filter` | The `OptionQuoteSheet` and `QuoteFilter` of `/calibrate-vol-surface`, same per-line rules; `quotes.underlying_id` must be `underlying_id`. Per expiry the out-of-the-money side (call iff `K ≥ F`) of every line that passes, kept when its mid is at least `1e-5 x spot` and has a Black-76 implied vol; an expiry with fewer than `min_quotes_per_expiry` such quotes is reported and left out. |
| `forwards` | Optional. Absent: per expiry `DF = D(T)` on `discounting_curve` and `F = S D_div(T) / D(T)` — what a note simulates. Present: the sheet's `F` and `DF` per listed expiry (unlisted expiries dropped), on curves built from them as `/calibrate-vol-surface` builds them, so the numbers are the calibrate-time ones. |
| `checks` | `fit` (default true), `arbitrage` (default true), `simulation` (default false); at least one. `arbitrage_grid` (default false, only with `arbitrage`, `400` otherwise): also return every point the local vol scan evaluated (`arbitrage.local_vol_grid`). |
| `simulation` | `MonteCarloSpec`, the structured note's table and rules: `paths`, `seed`, `sequence` (`SobolScrambled` with `scrambles` gives every repriced quote a randomised quasi-Monte Carlo standard error), `antithetic`, `brownian_bridge`, `steps_per_year` (required for a strike-dependent surface, absent for a constant or term vol), `local_vol_floor` (optional). Required iff `checks.simulation`. |
| `bands` | Edges of the summary table: moneyness `K / F` and time to expiry in years, each strictly increasing, finite, `> 0`. Defaults above. |

### Response

| Field | Meaning |
|---|---|
| `inputs_echo` | `volatility_id`, `shape` (`SmileCube3D`, `SviSlices`, `SsviSlices`, `Constant`, ...), `underlying_id`, `spot`, `discounting_curve`, `dividend_curve`, `forwards_source` (`"curves"` / `"request"`), `sheet_id`, the `filter` applied, the `checks`, the band edges applied. |
| `expiries[]` | Every sheet expiry in date order: `time`, `usable` / `dropped_reason`, `forward`, `discount_factor`, `quotes_used`, `quotes_dropped` and every `dropped` line with its reason. |
| `fit` | `quotes[]`: per used quote `expiry`, `time`, `strike`, `moneyness` (`K / F`), `option_type`, `bid`, `ask`, `mid`, `market_vol` (Black-76 vol of the mid), `bid_vol` / `ask_vol` (Black-76 vols of the bid and of the ask, the same side, forward and discount factor; absent when the price has no implied vol — a zero bid, a price at or below intrinsic — never 0), `model_vol` (the surface's), `model_price`, `inside_spread`, `vol_error = model_vol − market_vol`, `price_error = model_price − mid`. `bands[]`: one row per non-empty cell of moneyness band x maturity bucket (`moneyness_min/max`, `time_min/max`, a bound absent on an open end, lower bound inclusive): `count`, `inside`, `rms_vol_error`, `max_abs_vol_error`. `atm_error_per_expiry[]`: the quote nearest the money of each expiry and its vol error. Totals `count`, `inside`, `rms_vol_error`, `max_abs_vol_error`, `max_abs_price_error`. `verdict`: `pass` when at least 90 % of the quotes are inside and every at-the-money error is within 0.5 vol point, `fail` below 50 % inside, `warn` otherwise, with the numbers. |
| `arbitrage` | `local_vol_check`: the scan — times every expiry of the surface (the quoted expiries for a constant or term vol) itself (a simulation grid steps on it), the same ± 2e-4 years, the midpoints, and the last expiry − 1e-3; at each time 201 log-spaced strikes over the region of the next quoted expiry, together with the following one's within 2e-4 years of an expiry (a region: from the forward outwards, five standard deviations at the quotes' implied vols, plus the strikes quoted on both that expiry and the one before, within the surface's own strike limits and the quoted strikes), and, when a note clamps the local vol, the clamp's two edges at that time and the strikes 1e-3 in log-strike either side of each (up to 6 more points per time; the scan before 0.16.9 skipped the expiry itself, read no edge): `times`, `strikes`, `points`, `refused`, `first_refusal`, `min_local_variance` and where, `arbitrage_free`. `svi_slices[]` (SVI payload): per slice `butterfly_min_g` and its `k` on 201 points of the slice's strike range, `wing_slope = b (1 + |ρ|)` (Lee's bound 2), against the previous slice `calendar_min_dw` (smallest total variance increase at the same `k`), its `k` and `calendar_min_forward_vol`. `ssvi_check` and `ssvi_slices[]` (SSVI payload): the closed-form conditions violated, the numeric scan of `g` and `dw/dt`, per slice the condition margins. `violations`: the slice conditions broken, in words. `arbitrage_free`: no refusal and no violation. `verdict`. `clamp_edges[]`: the strike clamps a structured note applies when it reads this surface — `scope` `PerExpiry` (from the spec's per-expiry ranges — a grid's `local_vol_strike_min` / `_max`, the slices' `strike_min` / `strike_max` with `PerExpiry` — the edges a step at that `time` reads at: its range intersected with the next expiry's; between two expiries the clamp is the later expiry's range) or `Surface` (one range for the whole surface: a grid's edge strikes, the slices' widest range; repeated per expiry of the surface), `expiry`, `time`, `strike_min`, `strike_max` (the level the local vol is read at beyond the edge: the range moved inside by 1e-3 in log-strike; absent on an open side); empty when the surface is read unclamped (a constant or term vol: no local vol; a payload without strike limits, e.g. the eSSVI payload `/calibrate-vol-surface` returns). `local_vol_grid` (with `checks.arbitrage_grid`): `rows[]`, one per scan time in increasing time, each `time`, `strikes` (the strikes evaluated at that time, increasing: 201 over the regions read at that time plus the clamp edge points, so they differ from row to row), `local_vols` (0 at a refused point) and `refused` (indices into `strikes`); exactly the `points` of `local_vol_check` (rows × 201 plus the edge points), whose `min_local_variance` is the smallest squared local vol of the grid. About 5 000 points on an 8-expiry sheet, 10 000 to 20 000 on a long one. |
| `simulation` | `quotes[]`: per used quote `mc_price = DF x mean(max(±(S_T − K), 0))`, `standard_error`, `mc_vol` (Black-76 vol of `mc_price`, absent when it does not solve), `inside_spread`, `within_noise` (`bid − 3.5 SE ≤ mc_price ≤ ask + 3.5 SE`), `vol_error`, `price_error`; the same `bands[]`; `paths`, `time_steps`, `seed`, `count`, `inside`, `within_noise`, `max_abs_price_error`, `max_abs_vol_error`, `max_standard_error`; `verdict`: `pass` when at least 95 % are within the noise, `fail` below 80 %, `warn` otherwise. The grid is the used expiries refined by `steps_per_year`; a one-underlying structured note whose observation dates are among them draws the same stream on the same grid. |
| `timing` | Milliseconds per test and in total. |

Read the simulation against `standard_error`: at a few thousand paths the
deep wings of a short expiry are at the sampling limit, and "inside" is a
statement about the noise. On the committed Scotia synthetic surfaces (grid
and SVI payload) every option of the core set — expiries from the second
on, out-of-the-money mids of at least 0.25 % of the spot — is within 3.5
standard errors of its bid/ask at 2048 paths, and the mean vol error per
expiry is within one vol point from six months on; the 16-day expiry
carries a residual from its few Euler steps of the local vol. The same grid
read `Bilinear` reprices 2 to 3 vol points high at a year (the
interpolation loses the smile's curvature).

### Rejected requests

| Request | Status |
|---|---|
| `volatility_id`, `underlying_id`, `discounting_curve` or `quotes` missing | `400` |
| `volatility_id` an interest-rate or inflation vol | `400` naming `volatility_id` |
| `quotes.underlying_id` not `underlying_id`; `quotes.option_style` not `European`; a bad `filter` value | `400` naming the field |
| no check selected; `checks.simulation` without `simulation`, or `simulation` without it; a bad `MonteCarloSpec` value (`simulation.paths`, `.seed`, `.steps_per_year` required / must be absent, ...) | `400` naming the field |
| `bands.moneyness` / `bands.maturities` not finite, `≤ 0` or not strictly increasing | `400` naming the field |
| `forwards` with a bad entry; no usable expiry | `400` |
| the surface's local vol refuses along the simulated paths | `400` naming the vol (see the arbitrage test) |
| `volatility_id`, `underlying_id` or `discounting_curve` not in `pricing` | `404` |

### Data

`examples/data/vol_surface_validation/` carries one request per shape on
the synthetic Scotia NDX sheet (the grid, the SVI and the SSVI payload
`/calibrate-vol-surface` returns on it, one of them with the simulation)
and a vendor-style constant vol on the same sheet (README there).

## Correlation from price histories

`POST /calibrate-correlation` turns the price histories of two or more
underlyings into a `CorrelationMatrixSpec` ready for
`pricing.correlations.matrices`, with everything needed to reproduce it:
the dates common to every series inside a window, log or simple returns,
the sample correlation, optional shrinkage toward the constant-correlation
target (Ledoit-Wolf), and positive semi-definiteness enforced by an
eigenvalue floor. The engine never fetches closes: it receives them. There
is no `pricing` block and nothing is priced. A historical estimate is a
judgment input (the window, the frequency and the shrinkage are choices,
and the market's correlation is not the realised one); the structured
note's `correlation_markup` is where the desk's view goes.

### Request

```json
{
  "as_of_date": "2026-09-30",
  "series": [
    {"underlying_id": "NDX", "closes": [{"date": "2025-09-29", "value": 24611.35}, "..."]},
    {"underlying_id": "RTY", "closes": [{"date": "2025-09-29", "value": 2435.25}, "..."]}
  ],
  "estimator": {"window_days": 365, "returns": "Log", "frequency": "Daily",
                "shrinkage": "LedoitWolf", "min_overlap": 60, "eigenvalue_floor": 1e-8},
  "correlation_id": "NDX_RTY",
  "labels": ["NDX", "RTY"]
}
```

| Field | Meaning |
|---|---|
| `as_of_date` | Anchor of `window_days` and the date the estimate is labelled with. Required. Closes after it are used unless a window excludes them (documented, not an error). |
| `series[]` | At least two, distinct `underlying_id`s (the `EquityUnderlyingSpec.id`s the matrix will be used with: they become its labels). `closes[]` = `{date, value}` in strictly increasing date order, every value > 0, at least one entry. |
| `estimator.window_days` | Calendar days back from `as_of_date`: the window is `[as_of_date - window_days, as_of_date]`. `> 0`; `400` with `start_date` / `end_date`. |
| `estimator.start_date`, `end_date` | Explicit inclusive window, either bound optional. Absent and no `window_days`: every common date. `400` when `start_date` is after `end_date`. |
| `estimator.returns` | `Log` (default): `ln(P_t / P_{t-1})`; `Simple`: `P_t / P_{t-1} - 1`. |
| `estimator.frequency` | `Daily` (default): every common date. `Weekly`: every fifth common observation counted back from the last one (the most recent close is always used); the returns are then five-observation returns. |
| `estimator.shrinkage` | `None`, `LedoitWolf` (default) or `Fixed` (with `shrinkage_intensity` in `[0, 1]`, required iff `Fixed`). |
| `estimator.min_overlap` | Least number of common dates inside the window, before the frequency sampling (default 60, `>= 3`); `400` below it. |
| `estimator.eigenvalue_floor` | The eigenvalue negative ones are raised to when the matrix needs repair (default `1e-8`, in `[0, 1)`); see "Method". |
| `correlation_id` | Id of the returned spec. Required. |
| `labels` | Row/column order of the output, a permutation of the series ids (`400` otherwise). Absent = series order. |

### Method

Alignment: the observations used are the dates inside the window that every
series has (an inner join), in date order, then every fifth of them when
`Weekly`; at least three must remain. With `T` the number of returns
(`observations_used - 1`), `x_it` the return of series `i`, every sum in
date order:

```
m_i  = (1/T) Σ_t x_it,          y_it = x_it − m_i
S_ij = (1/T) Σ_t y_it y_jt                   (maximum-likelihood covariance)
r_ij = S_ij / sqrt(S_ii S_jj)                (the sample correlation; 1/T
                                              against 1/(T−1) cancels here)
annualised_volatility_i = sqrt(S_ii · T/(T−1) · 252 / step)   (unbiased, Act/252;
                                              step 1 Daily, 5 Weekly)
```

Shrinkage toward the constant-correlation target, Ledoit and Wolf (2004),
"Honey, I shrunk the sample covariance matrix": with `N` series the target
has every off-diagonal correlation equal to `rbar = mean of the r_ij, i < j`,
and the intensity is

```
pi_ij       = (1/T) Σ_t (y_it y_jt − S_ij)²,                    pi = Σ_ij pi_ij
theta_ii,ij = (1/T) Σ_t (y_it² − S_ii)(y_it y_jt − S_ij)
rho         = Σ_i pi_ii + Σ_{i≠j} (rbar/2) (sqrt(S_jj/S_ii) theta_ii,ij + sqrt(S_ii/S_jj) theta_jj,ij)
gamma       = Σ_ij (rbar sqrt(S_ii S_jj) [i≠j, else S_ii] − S_ij)²
delta       = max(0, min(1, ((pi − rho) / gamma) / T))
c_ij        = delta · rbar + (1 − delta) · r_ij     (i ≠ j),   c_ii = 1
```

With exactly two series the target is the sample correlation itself, so
`delta` is reported as 0 and the shrinkage changes nothing; the same for
`N >= 3` when every pair has the same sample correlation (`gamma = 0`).
`Fixed` uses the request's intensity in place of `delta`; `None` uses 0.

Eigenvalue floor: the smallest eigenvalue of the shrunk matrix (QuantLib
`SymmetricSchurDecomposition`) is reported; when it is below `-1e-10` (the
correlation registry's own acceptance rule, so a rank-deficient matrix such
as a perfectly correlated pair, eigenvalue 0, is returned as is) the matrix
is repaired as `V diag(max(lambda, eigenvalue_floor)) Vᵀ` rescaled to unit
diagonal (the structured note's bump repair with the floor in place of 0)
and `eigenvalue_floor_applied` is true, with the smallest eigenvalue of the
result next to it. A sample correlation is positive semi-definite in exact
arithmetic, and so are the constant-correlation target and every convex
combination of the two, so the floor meets rounding only, on a singular set
(a series that is a combination of the others, more series than returns);
it guarantees that the returned spec is accepted as a pricing input.

Every output is deterministic: the series are read in the order given and
every sum runs in the stated order, so the Python reference
`calibrate_correlation_ql` (tests/contract/ql_reference.py), which repeats
the arithmetic in plain Python, agrees with the engine to `1e-12`. The
algebra, in the same words, is in
`src/evaluators/correlation_calibration_evaluator.h`.

### Response

```json
{
  "correlation_spec": {"id": "NDX_RTY", "labels": ["NDX", "RTY"],
                       "values": {"n_rows": 2, "n_cols": 2, "values": [1.0, 0.747207, 0.747207, 1.0]}},
  "sample_correlation": [1.0, 0.747207, 0.747207, 1.0],
  "shrinkage_target": 0.747207, "shrinkage_intensity_used": 0.0,
  "eigenvalue_floor_applied": false,
  "smallest_eigenvalue_before": 0.252793, "smallest_eigenvalue_after": 0.252793,
  "observations_used": 253, "returns_used": 252,
  "first_date": "2025-09-29", "last_date": "2026-09-30",
  "series": [{"underlying_id": "NDX", "observations": 253, "dropped": 0, "annualised_volatility": 0.1991},
             {"underlying_id": "RTY", "observations": 253, "dropped": 0, "annualised_volatility": 0.1867}],
  "estimator_echo": {"start_date": "2025-09-29", "end_date": "2026-09-30", "returns": "Log",
                     "frequency": "Daily", "shrinkage": "None", "min_overlap": 60, "eigenvalue_floor": 1e-8}
}
```

`correlation_spec` is the matrix to paste (labels in the requested order,
values row-major); `sample_correlation` is the unshrunk matrix in the same
order, always returned next to it. `shrinkage_intensity_used` is 0 for
`None`, the Ledoit-Wolf value for `LedoitWolf`, the request's value for
`Fixed`. Per series, `observations` are the closes supplied and `dropped`
the ones not used (outside the window, on a date another series lacks, or
skipped by the weekly sampling); `observations - dropped` is
`observations_used` for every series. `annualised_volatility` is a
by-product (the realised vol of the returns used), not what pricing should
carry for a vol. `estimator_echo` is the estimator as resolved: the window
as explicit dates (never `window_days`), `shrinkage_intensity` present iff
`Fixed`; posting the same series with it as `estimator` reproduces the
response.

### Using the spec

Append `correlation_spec` to `pricing.correlations.matrices` and reference
its id from the note's `correlation_id`; its labels must be exactly the
note's underlying ids, so name the series after the `EquityUnderlyingSpec`
ids (`labels` reorders the output when the note lists them differently; the
engine permutes anyway). The desk's view goes on the note as
`correlation_markup` (see "Structured notes"): the estimate stays in the
request as it came out of this endpoint, the shift is echoed, and the
`market` diagnostic shows both.

### Rejected requests

| Request | Status |
|---|---|
| fewer than two `series`, a duplicate `underlying_id`, empty `closes` | `400` naming `series[i]` |
| closes not in strictly increasing date order, a close that is not finite and `> 0` | `400` naming `series[i].closes[k]` |
| `window_days` together with `start_date` / `end_date`, `window_days` 0, `start_date` after `end_date` | `400` naming the field |
| `shrinkage_intensity` missing with `Fixed`, outside `[0, 1]`, or given with another shrinkage | `400` naming `estimator.shrinkage_intensity` |
| `min_overlap` below 3, `eigenvalue_floor` outside `[0, 1)` | `400` naming the field |
| no date common to every series inside the window; fewer common dates than `min_overlap`; fewer than three observations after the weekly sampling | `400` with the window and the counts |
| `labels` not a permutation of the series ids | `400` naming the label |
| a malformed date, an unknown enum value, a missing `as_of_date` / `correlation_id` | `400` |

### Data

`examples/data/correlation/` carries two request files of public index
closes (Nasdaq-100, Russell 2000, S&P 500; index closes, Yahoo Finance
history pages): one year of daily NDX / RTY closes to the Scotia note's
as-of date, which reproduces the 0.747 that example is booked with, and a
three-series set to the JPMorgan note's date with Ledoit-Wolf shrinkage.
The workflow example (`examples/structured_note_workflow/`, `--closes`)
runs this endpoint ahead of the forwards and the surface.

## Hull-White engines and the forwarding curve

A `HullWhiteLattice` model (`SwaptionModelSpec`) is a one-factor Hull-White
model on the discount curve. The QuantLib engine that prices with it depends
on the curve the underlying's index projects on:

| The index projects on | `/price-swaption` | Calibration helpers (`/calibrate-swaption-model`, `param_mode: Calibrate`) |
| --- | --- | --- |
| the discount curve: the floating / overnight leg's `forwarding_curve` names its `discounting_curve` (in `SwaptionHwCalibrationSpec`, `forwarding_curve_id` equals `discount_curve_id`) | `TreeSwaptionEngine`, `lattice_steps` time steps | `JamshidianSwaptionEngine` |
| another curve: the two ids differ | `FdHullWhiteSwaptionEngine`, `lattice_steps` time steps | `FdHullWhiteSwaptionEngine`, 100 time steps |

The rule compares curve ids, not contents: a forwarding curve defined like
the discount curve under another id takes the second row. QuantLib's tree and
Jamshidian engines value the floating leg off the model's own curve, so a
separate forwarding curve would have no effect on them.
`FdHullWhiteSwaptionEngine` discounts on the model's curve and projects the
index on its forwarding curve through a second Hull-White model with the same
`a` and `sigma` (a deterministic basis between the two curves). It prices
`VanillaSwap` and `OisSwap` underlyings (QuantLib rebuilds the swap on the
forwarding curve) with European or Bermudan exercise. Both FD rows
use QuantLib's defaults for the rest of the grid: 100 short-rate points, no
damping steps, mesher epsilon `1e-5`, Douglas scheme. The calibration spec
has no grid field, so the helpers run on QuantLib's default 100 time steps.
The rebump greeks reprice on the same engine as the base price. The response
does not name the engine; `used_hw_*` report the parameters as before.

FD helpers cost about 10 to 20 times a Jamshidian helper. Through the JSON
gateway the shipped 2x2 calibration examples take 0.3 to 0.8 s instead of
about 0.2 s, a sigma-only fit on 50 helpers about 1.2 s (200 helpers: 4.7 s)
and a joint fit on a 4x4 grid about 3 s; a joint fit on 50 helpers or more
runs past the gateway's default 10 s deadline (`504`; raise
`QUANTRA_GATEWAY_DEADLINE_MS`, see `configuration.md`). Calibrate `sigma` only, as
recommended under "Hull-White calibration", or keep the grid small.

A callable bond's coupons are fixed and need no forwarding curve: it is
priced on `TreeCallableFixedRateBondEngine` with `tree_steps` either way.
Only a `param_mode: Calibrate` model whose `hw_calibration` names a
forwarding curve calibrates on the FD helpers above.

### Rejected requests on a forwarding curve

None of these falls back to the tree.

| Request | Status |
| --- | --- |
| `forwarding_curve` and `discounting_curve` (or `forwarding_curve_id` and `discount_curve_id`) with different day counters or reference dates: `FdHullWhiteSwaptionEngine` requires them equal | `400` naming both curves |
| `exercise_type: American`: the FD engine looks each exercise date up by its time and prices European and Bermudan exercise only | `400` naming `Swaption.exercise_type` |
| `settlement_type: Cash` with `settlement_method: ParYieldCurve`: the FD engine values the swap itself at exercise (physical or collateralized cash settlement) | `400` naming `Swaption.settlement_method` |
| an OIS underlying whose `lookback_days` makes a coupon starting on or after an exercise date observe rates before that date: the FD engine projects each coupon from the exercise date | `400` naming `Swaption.underlying.overnight_leg.coupons.lookback_days` |

## Hull-White calibration

`POST /calibrate-swaption-model`, and a swaption or callable bond whose model
has `param_mode: Calibrate`, fit Hull-White `(a, sigma)` to an ATM swaption
matrix with Levenberg-Marquardt (`SwaptionHwCalibrationSpec`). The helpers
are priced on `JamshidianSwaptionEngine`, or on `FdHullWhiteSwaptionEngine`
when `forwarding_curve_id` names another curve than `discount_curve_id` (see
"Hull-White engines and the forwarding curve").

**Recommendation for production use: `calibrate_a: false` with a market
mean reversion in `a_init`, calibrating `sigma` only.** On a market ATM
matrix the objective is almost flat in `a`: the sigma-only fit is
one-dimensional and well conditioned, while a joint fit lets the optimizer
wander along a plateau where the stopping point is decided by numerical
noise (the same request gave `a` = 1.2e-4 and 2.8e-4 on two QuantLib builds,
with a fit quality that differed by 0.08 %).

**Bounds on `a` (joint fit only).** When `calibrate_a` is true the fit is kept
inside `[a_lower, a_upper]`, default `[0.001, 1.0]`, and `a_init` is clipped
into that interval before the fit starts. Below about 1e-3 the model is
numerically flat in `a` and the fitted value is noise, so the optimizer is not
allowed there; above 1.0 mean reversion has no market meaning. Both fields are
optional on `SwaptionHwCalibrationSpec`; `a_lower` must be finite and > 0,
`a_upper` finite and > `a_lower` (`400` naming the field otherwise). They are
ignored for a sigma-only fit, where `a` stays exactly at `a_init` whatever
its value.

**Flatness diagnostic.** After a joint fit the engine re-evaluates the
objective at `2a` and `a/2` with `sigma` held at its calibrated value and
reports

- `a_flatness` = `1 - rmse / max(rmse(2a), rmse(a/2))`, in `[0, 1]`: 0 means
  the fit is no worse at a very different `a` (the surface does not pin it),
  values near 1 mean `a` is sharply identified;
- `a_poorly_identified` = `a_flatness < 0.01`.

Both are present iff `calibrate_a` is true (absent for a sigma-only fit), on
the calibrate response and as `used_hw_a_flatness` /
`used_hw_a_poorly_identified` on an inline-calibrated swaption. When
`a_poorly_identified` is true, `hw_a` is the point where the optimizer
stopped inside the box, not a market mean reversion: fix `a` and refit
`sigma`.

## Swaption greeks: units and definitions

`POST /price-swaption` can return greeks under two request flags in
`pricing.options`. Both report the same units, so the numbers are directly
comparable:

| Field | `swaption_pricing_details` (analytic) | `swaption_pricing_rebump` (bump-and-reprice) |
| --- | --- | --- |
| `delta` | dNPV for a 1bp move of the forward swap rate, annuity held fixed (currency per bp) | not produced (field absent) |
| `dv01` | equals `delta` | central difference of a +/-1bp parallel bump of the discounting and forwarding curves (currency per bp) |
| `gamma` | d2NPV/dF2 x 1e-8 (currency per bp^2) | second difference of the +/-1bp parallel curve bump |
| `vega` | dNPV for a 1bp (1e-4) move of the quoted vol (lognormal for Black, normal for Bachelier) | central difference of a +/-1bp vol bump |
| `theta` | pure time decay with forward, vol and annuity held fixed (-1/2 sigma^2 F^2 Gamma for Black, -1/2 sigma_N^2 Gamma for Bachelier), per calendar day | NPV(as_of + 1 calendar day) - NPV(as_of) after a clean one-day roll of the market (see below) |

The analytic values come from QuantLib's `BlackCalculator` /
`BachelierCalculator` built with discount `1`, multiplied by the swap annuity.
`atm_forward`, `annuity` and `delta` are filled only by
`swaption_pricing_details`; `implied_volatility` is reported whenever the
engine provides one. Every greek is an optional field (`= null` in the
schema): it is present exactly when it was computed. With
`swaption_pricing_rebump` alone, `delta`, `atm_forward` and `annuity` are
absent; with neither flag no greek is present at all.

The rebump roll rebuilds the market at `as_of_date + 1` with every explicit
`reference_date` (curves, helper curves, vol surfaces) shifted by the same
day, so the result equals `NPV(as_of_date + 1, reference dates + 1) -
NPV(as_of_date)` obtained from two plain requests. Date-anchored market data
(zero/discount/forward points pinned to a date, index fixings) is not shifted:
it describes the market, not the observer. The `used_atm_forward`,
`used_cube_node_atm` and `used_spread_from_atm` diagnostics are likewise
optional and absent when the vol surface carries no ATM level (or does not use
spread-from-ATM strikes).

Precedence: when both flags are set, the rebump `dv01`, `gamma`, `vega` and
`theta` overwrite the analytic ones; `delta`, `atm_forward` and `annuity` are
kept from the analytic pass.

## Response fields at their default value

Every scalar response field is serialized even when it equals its schema
default, so a `double` that is exactly `0.0` (for example a bond's
`accrued_amount` on a coupon date or a holiday `count`) is present in the JSON.
Fields declared optional (`= null` in the schema) are the exception: they are
absent until the engine sets them. A scalar that the engine computes only under
a request flag or condition (the swaption greeks, `atm_forward`, `annuity`,
the Hull-White `used_hw_*` diagnostics, `cms_swap_rate`, the CDS
`fair_spread`, every swap endpoint's `fair_rate` / `fair_spread`, the
`used_cms_*` block and the flow `kind`) is
declared optional for that reason, so its absence always means "not computed"
and a reported `0.0` always means "computed and equal to zero".
The CDS `fair_upfront` is not declared optional, but in the JSON it follows the
same rule: it is absent when QuantLib has no fair upfront, which is the case
once the upfront settlement date (`upfront_date`, else the trade date plus
`cash_settlement_days`) has passed, as for a seasoned trade. A FlatBuffers reader then sees the schema
default `0.0`.

## Service endpoints

| Endpoint | Returns |
| --- | --- |
| `GET /health` | Liveness. Cheap; no engine round-trip. |
| `GET /meta` | Service and version metadata: API version, build info, `schema_hash` (below), the product list, the endpoint list, and `capacity` (below). |
| `GET /status` | Runtime status, including Envoy worker membership when `QUANTRA_ENVOY_ADMIN` is set. |

`schema_hash` is the SHA-256 over the engine's FlatBuffers schema files
(`flatbuffers/fbs/*.fbs`, computed by `scripts/schema_hash.py` at build
time); the gRPC `Meta` reply carries the same value. It changes whenever a
schema file changes, and the Python client stores the value of its own
source tree as `quantra_client.SCHEMA_HASH`: request blocks packed by a
client are valid for an engine reporting the same hash (`docs/client.md`,
"Python client: request blocks").

### Load control and `capacity`

`GET /meta` carries a `capacity` block read from Envoy's admin interface
(`QUANTRA_ENVOY_ADMIN`):

```json
"capacity": {"workers": 4, "healthy": 4, "in_flight": 3, "pending": 0, "max_requests": 4}
```

| Field | Meaning |
| --- | --- |
| `workers` | Engine workers behind Envoy. |
| `healthy` | Workers passing Envoy's health check. |
| `in_flight` | Calls Envoy has sent to workers and is still waiting on. |
| `pending` | Calls waiting for a connection to a worker. |
| `max_requests` | Envoy's limit on calls in flight (`QUANTRA_MAX_REQUESTS`); `10000` when no limit was set. |

`capacity` is `null` when the admin interface is not configured or cannot be
read; `/meta` does not fail and stays fast (each admin read gives up after
200 ms). The counts are Envoy's: they count callers still waiting, not
computations. A worker stops a call whose caller has given up at its next
checkpoint (`configuration.md`, "What stops at the deadline"); for the few
computations that run to their end once started (a QuantLib optimiser or
finite-difference pricing), the worker can still be busy on a call that no
longer appears in `in_flight`.

With `QUANTRA_MAX_REQUESTS` set (see `configuration.md`, "Load control"), a
call that arrives while that many calls are in flight is refused at once with
`429` and `code_name` `RESOURCE_EXHAUSTED`. The engine does not queue calls:
back off and send the call again. Without the setting, a call that arrives
while every worker is busy waits behind one of them.

## gRPC callers

The same contract applies, minus the HTTP mapping: the engine returns the gRPC
status directly (`INVALID_ARGUMENT`, `ABORTED`, `UNIMPLEMENTED`,
`DEADLINE_EXCEEDED`, …) with the real cause in the status message.

A gRPC caller refused by the limit on calls in flight gets
`RESOURCE_EXHAUSTED` from Envoy, at once; the advice is the same as for
`429`.

An error's structured details (the `details` object of the JSON body) travel
in the trailing metadata key **`quantra-error-details-bin`**: the value is
the same JSON object, UTF-8 encoded. The `-bin` suffix makes it a binary
metadata entry, so gRPC libraries deliver the raw bytes (on the wire they are
base64-encoded; the libraries decode them). The status code and message are
unchanged, and the key is absent when there are no details. Reading it:
C++ `context.GetServerTrailingMetadata().find("quantra-error-details-bin")`
(or `QuantraClient::ErrorDetails(context)`); Python
`grpc.RpcError.trailing_metadata()` (the Python client raises `QuantraError`
with the parsed object in `.details` and the status code in `.code`). The
details of a curve build are a few hundred bytes, far below gRPC's default
metadata limit (8 KiB on most servers and proxies). `Meta` and
`grpc.health.v1.Health` are described in `client.md`.
