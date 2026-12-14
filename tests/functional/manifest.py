"""Functional parity catalog — single source of truth.

Every entry describes one "POST JSON to the server, compare the result against
an independent QuantLib reference" case. The same list drives:

  * tests/functional/test_functional_parity.py — the pytest suite that runs
    inside the gate (suite 3 of tests/run_all_tests.sh),
  * tests/functional/generate_catalog.py — the generator that renders the
    browsable CATALOG.md and catalog.html.

Field reference (all keys required unless noted):

  id          Stable, unique, kebab/snake identifier. Used as the pytest id.
  product     Product key from src/transport/product_catalog.h (picks the HTTP
              route, e.g. "vanilla_swap" -> POST /vanilla-swap).
  family      Catalog grouping, e.g. "IR Swaps". New families just work.
  title       One-line human name shown in the catalog.
  description What real-world instrument the case represents.
  request     Request JSON path relative to examples/data/.
  list_key    Response list holding the compared payload ("swaps", "bonds",
              ... for NPV cases; "results" for /bootstrap-curves and
              /sample-vol-surfaces series cases). Omitted (and forbidden) for
              compare="fields" cases, which compare named response fields.
  ql_pricer   Name of the reference pricer function in
              tests/contract/ql_reference.py (e.g. "price_vanilla_swap_ql").
  tolerance   Max allowed abs(api - quantlib). Default 0.01 for NPV cases (one
              cent on notionals of millions — the server and the reference
              build the same QuantLib objects, so parity is near machine
              precision). Series cases use SERIES_TOLERANCE (see below).
              Omitted (and forbidden) for compare="exact" cases, which have
              no tolerance at all.
  exercises   Short tags describing what the case covers; rendered in the
              catalog's "What it exercises" column.
  compare     Optional. "npv" (default): the reference returns a single float
              compared against list_key[0].npv. "series": the reference
              returns the sampled values ({series_name: [floats]} keyed
              like the response's series[].measure, or a flat list for a
              single series — /sample-vol-surfaces' results[0].vols is
              compared as that single series) and every point is compared
              element-wise. "exact": the reference returns the expected
              response value verbatim — a list of ISO date strings (calendar
              business days / holidays, list_key "dates") or a single date
              string (calendar advance, list_key "advanced_date") — and the
              response must equal it exactly (order and length included).
              "fields": for calibration endpoints returning a flat result
              object — the reference returns {dotted.response.path: float or
              [floats]} and each named field is compared within tolerance;
              a numeric path part indexes a list (fx_forwards.0.npv), so
              per-instrument responses with several compared fields (the FX
              forward's npv, fair forward, points and leg PVs) use it too.

To add a case: drop the request JSON under examples/data/ (IR swaps live in
examples/data/ir_swaps/, bonds in examples/data/bonds/, FRAs in
examples/data/fra/, caps/floors in examples/data/cap_floor/, swaptions in
examples/data/swaption/, CDS in examples/data/cds/, curve sampling in
examples/data/curves/, calendar utilities in examples/data/calendar/,
inflation swaps in examples/data/inflation/, equity options in
examples/data/equity/, FX forwards in examples/data/fx_forward/, cross-currency
swaps in examples/data/cross_currency_swap/, commodity swaps in
examples/data/commodity_swap/, commodity curve builds in
examples/data/commodity_curve/, structured notes in
examples/data/structured_note/, vol sampling and calibration in
examples/data/vol/, implied forwards in examples/data/implied_forwards/, vol
surfaces from quotes in examples/data/vol_surface/),
append a dict here, regenerate the catalog
(python3 tests/functional/generate_catalog.py inside the test image) and run
the gate. See tests/functional/README.md for the full walkthrough.
"""

DEFAULT_TOLERANCE = 0.01

# Tolerance for curve-series cases (zero rates, discount factors and forward
# rates are O(0.01-1.0), so the NPV default of 0.01 would be meaningless).
# Both sides construct identical QuantLib objects; the residual differences
# are bounded by the ~12 significant digits FlatBuffers prints response
# doubles with and by the two bootstrap accuracies (1e-15 server-side,
# QuantLib's 1e-12 default in the Python reference), i.e. ~1e-12. 1e-9 keeps
# three orders of margin over that noise floor while still being far below
# any economically meaningful gap (1e-9 in a rate is 1e-5 of a basis point).
# Vol-surface sampling cases (closed-form lookups on identically built
# structures, values O(0.005-0.4)) sit on the same noise floor and use the
# same tolerance.
SERIES_TOLERANCE = 1e-9
# FX forward cases compare every numeric response field (npv and leg PVs in
# currency units up to ~1e9 for USD/JPY, the fair forward and points in price
# units) against the same discount-factor algebra on the same QuantLib curves.
# The two bootstraps agree to ~1e-14 relative on the discount factors, so the
# amounts set the absolute tolerance; the rates are pinned at 1e-12 relative
# in tests/contract/fx_forward_test.py.
FX_FORWARD_TOLERANCE = 1e-4
# Cross-currency swap cases compare every scalar response field (npv, both
# legs' NPVs in their currencies and in the reporting currency, fair rate /
# spread, spot and as-of rate) with the
# reference's leg cash-flow algebra on the same curves; the strict per-field
# tolerances (1e-9 of the notional, 1e-11 on rates) are in
# tests/contract/cross_currency_swap_test.py.
CROSS_CURRENCY_SWAP_TOLERANCE = 1e-4

# Tolerance for calibration-output fields (Hull-White a/sigma, SABR
# alpha/beta/rho/nu, fit RMSEs — all O(0.001-1.0)). Both sides run the same
# QuantLib Levenberg-Marquardt code on identical inputs, and every cataloged
# calibration is deliberately well-conditioned (sharp minimum, parameters
# well inside their bounds), where the observed cross-side gaps are <3e-12.
# 1e-7 leaves five orders of headroom for optimizer stopping-point wobble
# across future compiler/QuantLib-build changes while remaining far below
# anything economically meaningful (1e-7 in a vol is a thousandth of a basis
# point). Ill-conditioned calibrations — flat objective valleys or
# boundary-pinned parameters, where the two builds legitimately stop at
# visibly different points — are excluded from the catalog instead of being
# hidden under a loose tolerance (see tests/functional/README.md).
CALIBRATION_TOLERANCE = 1e-7
# Implied-forward cases compare every fit output (forwards in index points,
# ~2e4; discount factors, yields and funding spreads O(1e-3 .. 1); residuals
# ~1e-12 on exact synthetic data) with the Python reference, which repeats the
# engine's weighted least squares in the same summation order on the same
# QuantLib discount factors: the observed gaps are at the last double digit.
# 1e-6 absolute is 5e-11 relative on a forward and far below any economic
# meaning (1e-6 in a yield is a hundredth of a basis point).
IMPLIED_FORWARDS_TOLERANCE = 1e-6
CORRELATION_TOLERANCE = 1e-10
# Vol-surface cases compare the forwards used, the per-expiry fit errors and
# SVI parameters, the grid strikes, every grid vol of the returned
# BlackVolSpec and the per-quote repricing (model vol and model price) with
# the Python reference, which runs the same QuantLib class
# (SviInterpolatedSmileSection) on the same inputs: the only differences are
# the last digits of the Python-side forward fit, so the SVI rows sit at 1e-6
# absolute (1e-4 vol point on a vol; 4e-11 relative on a model price in index
# points).
VOL_SURFACE_TOLERANCE = 1e-6
# The Andreasen-Huge rows compare the engine's two-stage calibration with
# QuantLib's AndreasenHugeVolatilityInterpl, which is its first stage (plain
# price errors). The second stage minimises the weighted vol errors at the
# quotes. On a sheet the model matches, it moves the surface only by what
# the first stage's stopping tolerance left: the measured gap on the
# examples is 7.3e-5 on one grid vol (above 1e-5 on 418 of 2376). 2e-4
# absolute is two hundredths of a vol point.
ANDREASEN_HUGE_TOLERANCE = 2e-4
# Structured-note cases compare every scalar the engine reports for the note
# (npv, standard error, the three cash-flow buckets with their standard
# errors, barrier-breach probability, expected life, per-event call / coupon
# probabilities, the coupon memory carried in) with
# tests/contract/ql_reference.structured_note_ql, a Python QuantLib Monte
# Carlo driven by the SAME random stream as the engine (same Sobol /
# Brownian-bridge sequence, time-major consumption, antithetic rule and
# summation order), so the two estimates are bit-identical up to the 12
# decimal places the JSON gateway prints (5e-13 absolute on amounts of up to
# ~1000 and on probabilities). 1e-9 keeps three orders of margin over that
# print floor and is far inside any Monte Carlo standard error; the same
# stream is what makes a tight tolerance possible on a simulated value (the
# stricter per-field rule, 1e-9 relative + 1e-11 absolute, is in
# tests/contract/structured_note_parity_test.py).
STRUCTURED_NOTE_TOLERANCE = 1e-9
# Hull-White swaption on a forwarding curve other than the discount curve:
# both sides run QuantLib's FdHullWhiteSwaptionEngine on the same grid and
# identically bootstrapped curves and agree bit for bit. 1e-6 (3e-11 relative
# on an NPV of ~3e4) leaves room for compiler or QuantLib-build noise, far
# below the ~4,500 the 20bp basis moves the price.
HW_FD_TOLERANCE = 1e-6
# Commodity swap cases compare every swap's npv, fair fixed price / fair
# spread and leg NPVs with ql_reference.commodity_swap_ql, an independent
# re-implementation of the averaging and discounting on the same QuantLib
# discount curve; the gaps are at the last printed digits. 1e-6 absolute is
# ~3e-11 relative on NPVs of ~4e4. The same examples are compared in full
# (every flow field and observation at 1e-10 relative, every delta at 1e-8,
# dates, contract months and sources exactly) by
# tests/contract/commodity_swap_test.py.
COMMODITY_SWAP_TOLERANCE = 1e-6
# Commodity curve build cases compare every priced month of every returned
# contract with ql_reference.build_commodity_curves_ql, an independent
# implementation of the fill rule; the response prints prices to 12
# decimals. The echo of the other fields and the report are compared by
# tests/contract/commodity_curve_build_test.py.
COMMODITY_CURVE_TOLERANCE = 1e-10
# Builds from monthly average quotes on a long strip: the solved month prices
# move by up to ~8,000 times a change in a quote (max_sensitivity), so the
# last printed digits of the quotes and rounding inside the two solves show
# at ~1e-9; 1e-6 absolute still pins every month.
COMMODITY_CURVE_STRIP_TOLERANCE = 1e-6

CASES = [
    # ------------------------------------------------------------------
    # IR Swaps — vanilla fixed vs IBOR
    # ------------------------------------------------------------------
    {
        "id": "irs_eur_5y_payer_fixed_30360_vs_euribor6m",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap, fixed 30/360 annual vs Euribor 6M",
        "description": (
            "Standard EUR interest rate swap: pay 3.20% fixed (annual, "
            "30/360) and receive Euribor 6M flat (semiannual, Act/360) on "
            "10m notional, TARGET calendar, Modified Following. Single "
            "deposit+swap curve used for discounting and projection."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_fixed_30360_vs_euribor6m.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "fixed 30/360 annual", "Euribor6M",
                      "single curve", "TARGET"],
    },
    {
        "id": "irs_eur_5y_receiver_fixed_30360_vs_euribor6m",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y receiver swap, fixed 30/360 annual vs Euribor 6M",
        "description": (
            "The receiver side of the baseline trade: receive 3.40% fixed "
            "(annual, 30/360), pay Euribor 6M flat. Fixed rate is above the "
            "5Y par rate, so the NPV is positive for the receiver."
        ),
        "request": "ir_swaps/irs_eur_5y_receiver_fixed_30360_vs_euribor6m.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["receiver", "fixed 30/360 annual", "Euribor6M",
                      "single curve"],
    },
    {
        "id": "irs_eur_7y_payer_fixed_act365_semiannual",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 7Y payer swap, fixed Act/365F semiannual vs Euribor 6M",
        "description": (
            "7Y swap with a semiannual Act/365 Fixed coupon on the fixed leg "
            "(both legs pay on the same semiannual dates). Exercises a "
            "different fixed-leg day count and payment frequency than the "
            "market-standard annual 30/360."
        ),
        "request": "ir_swaps/irs_eur_7y_payer_fixed_act365_semiannual.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "fixed Act/365F semiannual", "Euribor6M",
                      "7Y tenor"],
    },
    {
        "id": "irs_eur_4y_payer_vs_euribor3m_quarterly",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 4Y payer swap vs Euribor 3M quarterly",
        "description": (
            "4Y swap whose floating leg fixes on Euribor 3M and pays "
            "quarterly. Exercises resolving a 3M IndexDef (instead of the "
            "6M default) and a quarterly floating schedule."
        ),
        "request": "ir_swaps/irs_eur_4y_payer_vs_euribor3m_quarterly.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "Euribor3M", "quarterly floating leg",
                      "index tenor variation"],
    },
    {
        "id": "irs_eur_5y_payer_spread25bp_following_backward",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap, +25bp floating spread, Following/Backward",
        "description": (
            "5Y swap paying 3.30% fixed against Euribor 6M + 25bp. Schedules "
            "use the Following business-day convention and Backward date "
            "generation, exercising non-default schedule conventions and a "
            "non-zero floating spread."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_spread25bp_following_backward.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "floating spread +25bp", "Following convention",
                      "Backward date generation"],
    },
    {
        "id": "irs_eur_1y_payer_vs_euribor6m",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 1Y payer swap, money-market tenor",
        "description": (
            "Short-dated 1Y swap: pay 2.90% fixed (a single annual 30/360 "
            "coupon) against two semiannual Euribor 6M coupons. The curve's "
            "short end (deposits + 1Y par swap) dominates, exercising the "
            "shortest tenor a fixed-vs-IBOR swap is quoted at."
        ),
        "request": "ir_swaps/irs_eur_1y_payer_vs_euribor6m.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "1Y tenor", "single fixed coupon",
                      "Euribor6M", "curve short end"],
    },
    {
        "id": "irs_eur_30y_receiver_fixed_30360_vs_euribor6m",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 30Y receiver swap, long-dated",
        "description": (
            "Long-dated 30Y swap: receive 3.50% fixed (annual, 30/360), pay "
            "Euribor 6M flat, on a curve bootstrapped out to the 30Y par "
            "quote (2Y-30Y swaps). Exercises long-end bootstrapping and "
            "discounting over 60 semiannual floating periods."
        ),
        "request": "ir_swaps/irs_eur_30y_receiver_fixed_30360_vs_euribor6m.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["receiver", "30Y tenor", "long-end curve quotes",
                      "Euribor6M"],
    },
    {
        "id": "irs_eur_5y_payer_1y_forward_start",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap, 1Y forward starting",
        "description": (
            "Forward-starting trade: a 5Y payer swap whose schedules begin "
            "one year after the valuation date (effective 2026-01-19 vs "
            "as-of 2025-01-15), so every coupon, including the first "
            "floating fixing, is projected off the curve. The classic "
            "pre-hedge / delayed-start structure."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_1y_forward_start.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "forward starting", "deferred effective date",
                      "Euribor6M", "all fixings projected"],
    },
    {
        "id": "irs_eur_3y_payer_vs_euribor1m_monthly",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 3Y payer swap vs Euribor 1M monthly",
        "description": (
            "3Y swap whose floating leg fixes on Euribor 1M and pays "
            "monthly (36 floating coupons), with the curve bootstrapped "
            "from 1M-indexed par swaps. Exercises the shortest IBOR index "
            "tenor and a monthly floating schedule."
        ),
        "request": "ir_swaps/irs_eur_3y_payer_vs_euribor1m_monthly.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "Euribor1M", "monthly floating leg",
                      "index tenor variation"],
    },
    {
        "id": "irs_eur_5y_payer_end_of_month_schedules",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap, end-of-month schedule rolls",
        "description": (
            "5Y swap effective on 2025-02-28 (the last day of February) "
            "with end_of_month=true on both legs, so coupon dates roll to "
            "month-ends (Aug 31, Feb 28/29) instead of keeping the 28th. "
            "Exercises the schedule end-of-month rule end to end."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_end_of_month_schedules.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "end-of-month rule", "month-end effective date",
                      "Euribor6M"],
    },
    {
        "id": "irs_eur_2y_payer_imm_third_wednesday",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 2Y payer IMM swap (ThirdWednesday dates)",
        "description": (
            "IMM-dated 2Y swap running from the March 2025 IMM date "
            "(2025-03-19) to the March 2027 IMM date, with ThirdWednesday "
            "date generation on both legs so every coupon date is a third "
            "Wednesday. Floating leg fixes Euribor 3M quarterly, matching "
            "the futures-strip style schedule."
        ),
        "request": "ir_swaps/irs_eur_2y_payer_imm_third_wednesday.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "IMM dates", "ThirdWednesday date generation",
                      "Euribor3M", "quarterly floating leg"],
    },
    {
        "id": "irs_gbp_5y_payer_uk_calendar_act365_semiannual",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "GBP 5Y payer swap, UK calendar, Act/365F semiannual",
        "description": (
            "GBP-market-style 5Y swap: pay 4.35% fixed (semiannual, "
            "Act/365F) against a same-day-fixing 6M GBP IBOR-style index, "
            "both legs on the UnitedKingdom calendar. The curve is "
            "bootstrapped from UK-calendar deposits and semiannual Act/365F "
            "par swaps. Exercises a non-TARGET/non-US calendar, zero fixing "
            "days and GBP fixed-leg conventions."
        ),
        "request": "ir_swaps/irs_gbp_5y_payer_uk_calendar_act365_semiannual.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "GBP", "UnitedKingdom calendar",
                      "fixed Act/365F semiannual", "zero fixing days"],
    },
    {
        "id": "irs_eur_5y_payer_ois_discounted_multicurve",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap, OIS-discounted (multicurve)",
        "description": (
            "Post-2008 market-standard setup: coupons are projected off a "
            "Euribor 6M curve (deposit + swap quotes) while cash flows are "
            "discounted on a separate ESTR OIS curve. Exercises "
            "discounting_curve != forwarding_curve on a vanilla swap."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_ois_discounted_multicurve.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "multicurve", "OIS discounting",
                      "separate projection curve", "Euribor6M"],
    },

    # ------------------------------------------------------------------
    # IR Swaps — amortizing / step-up notionals (per-period notionals)
    # ------------------------------------------------------------------
    {
        "id": "irs_eur_5y_amortizing_payer_both_legs",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y amortizing payer swap, both legs (10m to 2m linear)",
        "description": (
            "Amortizing payer swap whose outstanding notional steps down "
            "linearly from 10m to 2m over five years on both legs (the fixed "
            "leg amortizes annually, the floating leg on the same profile "
            "twice a year). QuantLib::VanillaSwap cannot carry per-period "
            "notionals, so the server builds FixedRateLeg/IborLeg with "
            ".withNotionals and prices a generic Swap. Exercises the "
            "amortizing swap path end to end."
        ),
        "request": "ir_swaps/irs_eur_5y_amortizing_payer.json",
        "list_key": "swaps",
        "ql_pricer": "price_amortizing_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "amortizing both legs", "per-period notionals",
                      "generic Swap from legs", "Euribor6M"],
    },
    {
        "id": "irs_eur_5y_stepup_fixed_leg_only",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y step-up swap, fixed leg only (2m to 10m increasing)",
        "description": (
            "Step-up (accreting) swap whose fixed-leg notional increases "
            "from 2m to 10m over five years while the floating leg keeps a "
            "constant 10m notional. Proves the per-period notionals vector is "
            "used exactly as given (increasing, not assumed decreasing) and "
            "that a single leg can amortize while the other stays constant."
        ),
        "request": "ir_swaps/irs_eur_5y_stepup_fixed_only.json",
        "list_key": "swaps",
        "ql_pricer": "price_amortizing_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "step-up fixed leg", "constant floating leg",
                      "increasing notionals", "asymmetric legs"],
    },
    {
        "id": "irs_eur_5y_constant_via_notionals_control",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y swap, constant notional expressed via the vector",
        "description": (
            "Control case: the baseline 5Y payer swap with an all-equal "
            "per-period notionals vector on both legs. The server takes the "
            "amortizing generic-Swap path while the QuantLib reference prices "
            "the plain constant-notional VanillaSwap, so a match proves the "
            "two paths are numerically equivalent for a flat notional profile."
        ),
        "request": "ir_swaps/irs_eur_5y_constant_via_notionals.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["constant notionals via vector", "path equivalence",
                      "VanillaSwap parity", "payer"],
    },
    {
        "id": "irs_eur_5y_payer_euribor6m_in_arrears",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap, in-arrears Euribor 6M floating leg",
        "description": (
            "5Y payer swap whose floating leg fixes in arrears "
            "(in_arrears=true): each coupon fixes at the end of its accrual "
            "period instead of the start. QuantLib::VanillaSwap cannot express "
            "an in-arrears leg, so the server builds an IborLeg with "
            ".inArrears(true) and prices a generic Swap; the reference mirrors "
            "this with a zero-vol Black pricer. On the upward-sloping curve the "
            "shifted fixing dates read higher forwards than the in-advance "
            "trade, so the NPVs differ."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_euribor6m_in_arrears.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "in-arrears floating leg", "shifted fixing date",
                      "generic Swap from legs", "Euribor6M"],
    },

    # ------------------------------------------------------------------
    # IR Swaps — OIS (compounded overnight)
    # ------------------------------------------------------------------
    {
        "id": "ois_eur_5y_payer_estr",
        "product": "ois_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer OIS vs ESTR (compounded)",
        "description": (
            "5Y overnight indexed swap: pay 2.70% fixed (annual, Act/360), "
            "receive daily-compounded ESTR. The curve is bootstrapped from "
            "OIS par quotes, so the same instrument family prices the curve "
            "and the trade."
        ),
        "request": "ir_swaps/ois_eur_5y_payer_estr.json",
        "list_key": "swaps",
        "ql_pricer": "price_ois_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "OIS", "ESTR compounded",
                      "curve from OIS quotes"],
    },
    {
        "id": "ois_eur_2y_receiver_estr_spread10bp_quarterly",
        "product": "ois_swap",
        "family": "IR Swaps",
        "title": "EUR 2Y receiver OIS vs ESTR + 10bp, quarterly",
        "description": (
            "2Y OIS from the receiver side with quarterly payments on both "
            "legs and a +10bp spread over compounded ESTR on the overnight "
            "leg. Exercises payment frequency and overnight-leg spread."
        ),
        "request": "ir_swaps/ois_eur_2y_receiver_estr_spread10bp_quarterly.json",
        "list_key": "swaps",
        "ql_pricer": "price_ois_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["receiver", "OIS", "ESTR compounded",
                      "overnight spread +10bp", "quarterly payments"],
    },
    {
        "id": "ois_eur_5y_payer_estr_payment_lag2",
        "product": "ois_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer OIS vs ESTR, 2-day payment lag",
        "description": (
            "5Y ESTR OIS paying 2.68% fixed with a 2-business-day payment "
            "lag on the TARGET payment calendar, the standard settlement "
            "delay for cleared OIS. Coupon payment dates land two business "
            "days after each accrual period ends on both legs."
        ),
        "request": "ir_swaps/ois_eur_5y_payer_estr_payment_lag2.json",
        "list_key": "swaps",
        "ql_pricer": "price_ois_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "OIS", "ESTR compounded",
                      "payment lag 2 days"],
    },
    {
        "id": "ois_usd_3y_payer_sofr",
        "product": "ois_swap",
        "family": "IR Swaps",
        "title": "USD 3Y payer OIS vs SOFR (compounded)",
        "description": (
            "3Y USD SOFR OIS: pay 4.05% fixed (annual, Act/360), receive "
            "daily-compounded SOFR, on the US government bond (SIFMA) "
            "calendar. Exercises a non-TARGET calendar and a USD overnight "
            "index."
        ),
        "request": "ir_swaps/ois_usd_3y_payer_sofr.json",
        "list_key": "swaps",
        "ql_pricer": "price_ois_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["payer", "OIS", "SOFR compounded", "USD",
                      "US government bond calendar"],
    },

    # ------------------------------------------------------------------
    # IR Swaps — tenor basis (float vs float)
    # ------------------------------------------------------------------
    {
        "id": "basis_eur_5y_euribor3m_plus5bp_vs_euribor6m",
        "product": "basis_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y tenor basis: Euribor 3M + 5bp vs Euribor 6M",
        "description": (
            "5Y tenor basis swap paying Euribor 3M + 5bp quarterly and "
            "receiving Euribor 6M flat semiannually, both projected and "
            "discounted on one curve. Exercises the float-vs-float product "
            "with a basis spread."
        ),
        "request": "ir_swaps/basis_eur_5y_euribor3m_plus5bp_vs_euribor6m.json",
        "list_key": "swaps",
        "ql_pricer": "price_basis_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["tenor basis", "Euribor3M vs Euribor6M",
                      "basis spread +5bp", "single curve"],
    },
    {
        "id": "basis_eur_5y_3m_vs_6m_ois_discounted_multicurve",
        "product": "basis_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y tenor basis, per-leg curves, OIS-discounted",
        "description": (
            "Fully multicurve tenor basis: the 3M leg projects off a 3M "
            "curve, the 6M leg off a 6M curve, and both legs discount on an "
            "ESTR OIS curve (three curves in one request). Exercises "
            "per-leg forwarding curves plus OIS discounting."
        ),
        "request": "ir_swaps/basis_eur_5y_3m_vs_6m_ois_discounted_multicurve.json",
        "list_key": "swaps",
        "ql_pricer": "price_basis_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["tenor basis", "multicurve", "per-leg projection curves",
                      "OIS discounting", "three curves"],
    },

    # ------------------------------------------------------------------
    # IR Swaps — CMS (fixed vs constant-maturity-swap floating leg)
    # ------------------------------------------------------------------
    {
        "id": "cms_eur_5y_payer_cms10y_vs_fixed_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs CMS 10Y (LinearTsr, 20% vol)",
        "description": (
            "5Y EUR swap paying 3.00% fixed (annual, 30/360) and receiving a "
            "CMS 10Y leg (quarterly, Act/360) on 10m notional. The CMS coupon "
            "fixes off the EUR_SWAP_6M constant-maturity 10Y swap rate, priced "
            "with the LinearTsrPricer (mean reversion 0.03) against a flat 20% "
            "lognormal swaption vol. Exercises the fixed-vs-CMS product path, "
            "the swap-index construction and the LinearTsr convexity adjustment."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms10y_vs_fixed_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "CMS 10Y", "LinearTsr pricer",
                      "constant swaption vol", "convexity adjustment"],
    },
    {
        "id": "cms_eur_5y_receiver_cms10y_gearing_spread_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y receiver, fixed vs geared+spread CMS 10Y (LinearTsr)",
        "description": (
            "5Y EUR swap receiving 2.50% fixed (annual, 30/360) and paying a "
            "CMS 10Y leg geared at 0.80 with a +25bp spread (quarterly, "
            "Act/360). Coupon = notional * accrual * (0.80 * CMS10Y + 0.0025), "
            "priced with LinearTsr against a flat 20% lognormal vol. Exercises "
            "the CMS gearing and spread coupon-formula fields."
        ),
        "request": "ir_swaps/cms_eur_5y_receiver_cms10y_gearing_spread_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "gearing 0.80", "spread +25bp",
                      "LinearTsr pricer", "receiver"],
    },
    {
        "id": "cms_eur_5y_payer_cms10y_hagan_analytic",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs CMS 10Y (Analytic Hagan)",
        "description": (
            "The baseline fixed-vs-CMS 10Y swap repriced with the "
            "AnalyticHaganPricer (Standard yield-curve model, mean reversion "
            "0.02) instead of LinearTsr. Exercises the analytic Hagan-Conundrum "
            "convexity pricer and the yield-curve-model / mean-reversion "
            "pricer configuration."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms10y_hagan_analytic.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "AnalyticHagan pricer", "Standard model",
                      "mean reversion 0.02"],
    },
    {
        "id": "cms_eur_5y_payer_cms10y_hagan_numeric",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs CMS 10Y (Numeric Hagan)",
        "description": (
            "The baseline fixed-vs-CMS 10Y swap repriced with the "
            "NumericHaganPricer (Standard model, mean reversion 0.03, default "
            "integration limits). Exercises the numeric Hagan-Conundrum "
            "integration path."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms10y_hagan_numeric.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "NumericHagan pricer", "Standard model",
                      "numeric integration"],
    },
    {
        "id": "cms_eur_5y_payer_cms2y_atm_matrix_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs CMS 2Y (ATM vol matrix)",
        "description": (
            "5Y EUR swap paying fixed and receiving a CMS 2Y leg, priced with "
            "LinearTsr against a term-structured ATM swaption vol matrix "
            "(expiries 1Y/5Y/10Y, tenors 2Y/10Y). The short 2Y constant "
            "maturity reads the 2Y-tenor column of the surface, exercising the "
            "vol matrix at a different point than the 10Y case."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms2y_atm_matrix_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "CMS 2Y", "ATM vol matrix",
                      "vol surface interpolation", "LinearTsr pricer"],
    },
    {
        "id": "cms_eur_5y_payer_cms10y_atm_matrix_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs CMS 10Y (ATM vol matrix)",
        "description": (
            "The same 5Y swap receiving a CMS 10Y leg against the same ATM "
            "swaption vol matrix, so the CMS coupon reads the 10Y-tenor column "
            "of the surface. Paired with the CMS 2Y case, it exercises the vol "
            "matrix at two different tenor points."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms10y_atm_matrix_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "CMS 10Y", "ATM vol matrix",
                      "vol surface interpolation", "LinearTsr pricer"],
    },
    {
        "id": "cms_eur_5y_payer_cms10y_capped_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs capped CMS 10Y (LinearTsr)",
        "description": (
            "The baseline fixed-vs-CMS 10Y swap with the received CMS coupons "
            "capped at 3.20% (near ATM, so the cap bites). QuantLib prices the "
            "leg as CappedFlooredCmsCoupons through the same LinearTsr coupon "
            "pricer; the cap truncates the upside, so the swap NPV falls well "
            "below the uncapped case. Exercises the CMS cap field."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms10y_capped_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "capped CMS coupon", "CappedFlooredCmsCoupon",
                      "LinearTsr pricer"],
    },
    {
        "id": "cms_eur_5y_payer_cms10y_floored_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs floored CMS 10Y (LinearTsr)",
        "description": (
            "The baseline fixed-vs-CMS 10Y swap with the received CMS coupons "
            "floored at 3.70% (above the forward CMS rate, so the floor bites). "
            "The floor lifts the coupon downside, raising the swap NPV above the "
            "unfloored case. Exercises the CMS floor field."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms10y_floored_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "floored CMS coupon", "CappedFlooredCmsCoupon",
                      "LinearTsr pricer"],
    },
    {
        "id": "cms_eur_5y_payer_cms10y_collared_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs collared CMS 10Y (LinearTsr)",
        "description": (
            "The baseline fixed-vs-CMS 10Y swap with the received CMS coupons "
            "collared between a 3.00% floor and a 4.00% cap. Exercises applying "
            "both cap and floor to the same CMS leg simultaneously."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms10y_collared_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "collared CMS coupon", "cap and floor",
                      "LinearTsr pricer"],
    },
    {
        "id": "cms_eur_5y_receiver_cms10y_gearing_spread_capped_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y receiver, capped geared+spread CMS 10Y (LinearTsr)",
        "description": (
            "The geared (0.80) + spread (+25bp) CMS 10Y receiver leg, additionally "
            "capped at 3.00%. Confirms the cap interacts correctly with gearing "
            "and spread on the same coupon (QuantLib applies the cap on the "
            "gearing/spread-adjusted coupon rate)."
        ),
        "request": "ir_swaps/cms_eur_5y_receiver_cms10y_gearing_spread_capped_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "capped CMS coupon", "gearing 0.80",
                      "spread +25bp", "LinearTsr pricer"],
    },
    {
        "id": "cms_eur_5y_payer_cms10y_capped_hagan_analytic",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer, fixed vs capped CMS 10Y (Analytic Hagan)",
        "description": (
            "The capped fixed-vs-CMS 10Y swap repriced with the AnalyticHagan "
            "pricer, proving the CappedFlooredCmsCoupons price through the "
            "Hagan-Conundrum convexity pricer as well as LinearTsr."
        ),
        "request": "ir_swaps/cms_eur_5y_payer_cms10y_capped_hagan_analytic.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "capped CMS coupon", "AnalyticHagan pricer",
                      "CappedFlooredCmsCoupon"],
    },
    {
        "id": "cms_eur_5y_receiver_cms10y_neg_gearing_capped_lineartsr",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y receiver, negative-geared capped CMS 10Y (LinearTsr)",
        "description": (
            "A CMS 10Y leg geared at -0.50 with a +5.00% spread and a 3.00% cap. "
            "With a negative gearing QuantLib gives the cap/floor its "
            "CappedFlooredCoupon effective-bound semantics; this case confirms "
            "the server and native QuantLib agree on that corner (no custom "
            "server logic — the cap is passed straight to QuantLib)."
        ),
        "request": "ir_swaps/cms_eur_5y_receiver_cms10y_neg_gearing_capped_lineartsr.json",
        "list_key": "swaps",
        "ql_pricer": "price_cms_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["CMS leg", "capped CMS coupon", "negative gearing",
                      "CappedFlooredCoupon semantics", "LinearTsr pricer"],
    },

    # ------------------------------------------------------------------
    # Bonds — fixed-rate
    # ------------------------------------------------------------------
    {
        "id": "frb_eur_5y_at_par_annual_30360",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y fixed-rate bond at the curve (annual 30/360)",
        "description": (
            "New-issue 5Y EUR benchmark-style bond: 3.10% annual coupon "
            "(30/360) on 1m face, TARGET calendar, Modified Following. The "
            "coupon sits at the curve's 5Y par swap quote, so the bond "
            "prices close to par. Discounted on a deposit+swap curve."
        ),
        "request": "bonds/frb_eur_5y_at_par_annual_30360.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["fixed coupon at the curve", "annual 30/360",
                      "TARGET", "deposit+swap curve"],
    },
    {
        "id": "frb_eur_7y_premium_semiannual_actactbond",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 7Y premium bond, 5.25% semiannual Act/Act",
        "description": (
            "Seasoned-style high-coupon issue: 5.25% paid semiannually "
            "(ActualActual Bond basis) against a ~3.1% curve, so the bond "
            "trades well above par. Exercises a semiannual fixed schedule "
            "and the Act/Act bond-basis accrual day count."
        ),
        "request": "bonds/frb_eur_7y_premium_semiannual_actactbond.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["premium bond", "semiannual coupon",
                      "ActualActualBond accrual", "7Y maturity"],
    },
    {
        "id": "frb_eur_5y_discount_quarterly_act365f",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y discount bond, 1.25% quarterly Act/365F",
        "description": (
            "Low-coupon bond issued in a lower-rate era: 1.25% paid "
            "quarterly (Act/365F) against a ~3.1% curve, so it prices at a "
            "clear discount to par. Exercises a quarterly fixed schedule "
            "and Act/365F accrual."
        ),
        "request": "bonds/frb_eur_5y_discount_quarterly_act365f.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["discount bond", "quarterly coupon",
                      "Act/365F accrual"],
    },
    {
        "id": "frb_eur_10y_zero_coupon",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 10Y zero-coupon bond (0% rate, bullet redemption)",
        "description": (
            "Pure discount instrument: a 10Y bond with a 0% coupon rate, so "
            "the only cash flow is the 100 redemption at maturity and the "
            "NPV is the 10Y discount factor times face. Exercises the "
            "rate=0 edge and redemption-only pricing."
        ),
        "request": "bonds/frb_eur_10y_zero_coupon.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["zero coupon (rate 0)", "redemption-only cash flow",
                      "10Y maturity"],
    },
    {
        "id": "frb_usd_5y_on_discount_factor_curve",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "USD 5Y bond discounted on an explicit discount-factor curve",
        "description": (
            "A 5Y 3.0% annual bond (30/360, 1m face) discounted on a curve "
            "defined directly by seven explicit discount factors "
            "(InterpolatedDiscount, LogLinear) rather than bootstrapped from "
            "rate helpers. Exercises the new DiscountFactorPoint curve feeding "
            "a QuantLib InterpolatedDiscountCurve as a bond discounting curve; "
            "the pillars span past the final cash flow so no extrapolation is "
            "needed."
        ),
        "request": "bonds/frb_usd_5y_on_discount_factor_curve.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["fixed coupon", "annual 30/360",
                      "InterpolatedDiscount discount curve",
                      "DiscountFactorPoint"],
    },
    {
        "id": "frb_chf_5y_on_negative_rate_discount_factor_curve",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "CHF 5Y bond discounted on a negative-rate discount-factor curve",
        "description": (
            "A 5Y 0.25% annual bond (30/360, 1m face) discounted on an "
            "illustrative negative-rate curve defined directly by ten "
            "explicit discount factors (InterpolatedDiscount, LogLinear): "
            "zero rates of about -0.75% at the short end rising to +0.35% "
            "at 20Y, so seven of the nine pillars carry a discount factor "
            "above 1. Exercises DiscountFactorPoint values above 1 feeding "
            "a QuantLib InterpolatedDiscountCurve as a bond discounting "
            "curve; the pillars span past the final cash flow so no "
            "extrapolation is needed. TARGET calendar for the schedule."
        ),
        "request": "bonds/frb_chf_5y_on_negative_rate_discount_factor_curve.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["fixed coupon", "annual 30/360",
                      "InterpolatedDiscount discount curve",
                      "DiscountFactorPoint", "discount factors above 1",
                      "negative rates"],
    },
    {
        "id": "frb_usd_5y_on_forward_rate_curve",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "USD 5Y bond discounted on an explicit forward-rate curve",
        "description": (
            "A 5Y 3.0% annual bond (30/360, 1m face) discounted on a curve "
            "defined directly by six explicit instantaneous, "
            "continuously-compounded forward rates interpolated linearly "
            "(InterpolatedFwd, Linear) rather than bootstrapped from rate "
            "helpers. Exercises the new ForwardRatePoint curve feeding a "
            "QuantLib InterpolatedForwardCurve as a bond discounting curve; the "
            "nodes span past the final cash flow so no extrapolation is needed."
        ),
        "request": "bonds/frb_usd_5y_on_forward_rate_curve.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["fixed coupon", "annual 30/360",
                      "InterpolatedFwd discount curve",
                      "ForwardRatePoint"],
    },
    {
        "id": "frb_eur_2y_settlement_t3_annual_30360",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 2Y short bond, T+3 settlement",
        "description": (
            "Short-dated 2Y note paying 3.05% annually (30/360) with "
            "3-business-day settlement instead of the usual T+2, so the "
            "bond's own settlement date drives the NPV anchor. Exercises "
            "the settlement-days field and the curve's short end."
        ),
        "request": "bonds/frb_eur_2y_settlement_t3_annual_30360.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["2Y maturity", "settlement days T+3",
                      "annual 30/360", "curve short end"],
    },
    {
        "id": "frb_eur_30y_long_dated_annual_30360",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 30Y long-dated bond, 3.50% annual",
        "description": (
            "Long-end issue: 3.50% annual coupon (30/360) maturing in 30 "
            "years, discounted on a curve bootstrapped out to the 30Y par "
            "swap quote (15Y/20Y/30Y pillars). Exercises long-end "
            "bootstrapping and discounting of 30 coupon dates."
        ),
        "request": "bonds/frb_eur_30y_long_dated_annual_30360.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["30Y maturity", "long-end curve quotes",
                      "annual 30/360"],
    },
    {
        "id": "frb_usd_10y_treasury_semiannual_zero_curve",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "USD 10Y Treasury-style bond on a zero curve",
        "description": (
            "US Treasury-style note: 4.25% semiannual coupon (Act/Act Bond "
            "basis) issued 2024-02-15 and maturing 2034-02-15, so it is "
            "seasoned at the 2025-01-15 valuation date (one coupon already "
            "paid). US government bond calendar, Unadjusted backward "
            "schedule, T+1 settlement, discounted on an explicit "
            "zero-rate curve. Exercises a non-TARGET calendar, a seasoned "
            "schedule with past coupons and the zero-curve path."
        ),
        "request": "bonds/frb_usd_10y_treasury_semiannual_zero_curve.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["USD", "US government bond calendar", "seasoned bond",
                      "zero-rate curve", "Backward Unadjusted schedule",
                      "T+1 settlement"],
    },
    {
        "id": "frb_eur_6y_redemption_101_5_preceding_payments",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 6Y bond, 101.5 redemption, Preceding payments",
        "description": (
            "6Y 3.30% annual bond redeemed at 101.5% of face (make-whole "
            "style premium redemption) whose coupon dates stay unadjusted "
            "on the 17th but whose payments roll backward (Preceding) when "
            "that is a weekend — Jan 17 falls on a Saturday in 2026 and a "
            "Sunday in 2027. Exercises a non-par redemption and a "
            "non-default payment convention."
        ),
        "request": "bonds/frb_eur_6y_redemption_101_5_preceding_payments.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["non-par redemption 101.5", "Preceding payment convention",
                      "Unadjusted schedule"],
    },
    {
        "id": "frb_eur_5y_amortizing_linear",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y amortizing fixed-rate bond (1m to 0.2m linear)",
        "description": (
            "Sinking-fund style amortizing bond: 3.10% annual coupon whose "
            "outstanding notional steps down linearly from 1m to 0.2m over "
            "five years, so each coupon accrues on a smaller principal and "
            "part of the notional is redeemed every year. Priced as a "
            "QuantLib AmortizingFixedRateBond. Exercises the amortizing "
            "fixed-bond path end to end."
        ),
        "request": "bonds/frb_eur_5y_amortizing_linear.json",
        "list_key": "bonds",
        "ql_pricer": "price_amortizing_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["amortizing fixed bond", "per-period notionals",
                      "sinking fund", "annual 30/360"],
    },
    {
        "id": "frb_eur_5y_constant_via_notionals_control",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y fixed bond, constant notional expressed via the vector",
        "description": (
            "Control case: the at-par 5Y fixed bond with an all-equal "
            "per-period notionals vector. The server takes the "
            "AmortizingFixedRateBond path while the QuantLib reference prices "
            "the plain constant-face FixedRateBond, so a match proves the two "
            "paths are numerically equivalent for a flat notional profile."
        ),
        "request": "bonds/frb_eur_5y_constant_via_notionals.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["constant notionals via vector", "path equivalence",
                      "FixedRateBond parity"],
    },

    # ------------------------------------------------------------------
    # Bonds — floating-rate
    # ------------------------------------------------------------------
    {
        "id": "frn_eur_5y_euribor6m_flat_semiannual",
        "product": "floating_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y FRN on Euribor 6M flat",
        "description": (
            "Plain-vanilla floater: semiannual coupons fixing on Euribor 6M "
            "flat (Act/360) on 1m face, projected and discounted on the "
            "same deposit+swap curve, so the bond prices close to par. The "
            "baseline floating-rate case."
        ),
        "request": "bonds/frn_eur_5y_euribor6m_flat_semiannual.json",
        "list_key": "bonds",
        "ql_pricer": "price_floating_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["FRN", "Euribor6M", "zero spread", "single curve"],
    },
    {
        "id": "frn_eur_4y_euribor3m_quarterly_spread40bp",
        "product": "floating_rate_bond",
        "family": "Bonds",
        "title": "EUR 4Y FRN, Euribor 3M + 40bp quarterly",
        "description": (
            "Credit-spread floater: quarterly coupons paying Euribor 3M "
            "plus a 40bp margin, with the curve bootstrapped from "
            "3M-indexed par swaps. Exercises the 3M index tenor, a "
            "quarterly schedule and a non-zero coupon spread."
        ),
        "request": "bonds/frn_eur_4y_euribor3m_quarterly_spread40bp.json",
        "list_key": "bonds",
        "ql_pricer": "price_floating_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["FRN", "Euribor3M", "spread +40bp",
                      "quarterly coupons"],
    },
    {
        "id": "frn_eur_5y_euribor6m_ois_discounted_multicurve",
        "product": "floating_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y FRN, OIS-discounted (multicurve)",
        "description": (
            "Post-2008 multicurve setup on a floater: coupons project off a "
            "Euribor 6M deposit+swap curve while cash flows discount on a "
            "separate ESTR OIS curve, so the bond prices above par (OIS "
            "discounting below the projected coupons). Exercises "
            "forwarding_curve != discounting_curve on a bond."
        ),
        "request": "bonds/frn_eur_5y_euribor6m_ois_discounted_multicurve.json",
        "list_key": "bonds",
        "ql_pricer": "price_floating_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["FRN", "multicurve", "OIS discounting",
                      "separate projection curve", "Euribor6M"],
    },
    {
        "id": "frn_eur_3y_euribor6m_act365f_accrual",
        "product": "floating_rate_bond",
        "family": "Bonds",
        "title": "EUR 3Y FRN, Act/365F accrual vs Act/360 index",
        "description": (
            "3Y floater whose coupons accrue on Act/365F while the "
            "underlying Euribor 6M index stays on its market-standard "
            "Act/360, so the coupon amounts pick up the day-count "
            "mismatch. Exercises the bond-level accrual day count "
            "independently of the index convention."
        ),
        "request": "bonds/frn_eur_3y_euribor6m_act365f_accrual.json",
        "list_key": "bonds",
        "ql_pricer": "price_floating_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["FRN", "Act/365F accrual", "index day count mismatch",
                      "Euribor6M"],
    },
    {
        "id": "frn_eur_2y_euribor6m_same_day_fixing",
        "product": "floating_rate_bond",
        "family": "Bonds",
        "title": "EUR 2Y FRN, same-day fixing (0 fixing days)",
        "description": (
            "2Y floater whose bond-level fixing_days is 0, overriding the "
            "index's 2-day fixing lag so every coupon fixes on its accrual "
            "start date. Exercises the bond-level fixing-days override on "
            "the floating coupons."
        ),
        "request": "bonds/frn_eur_2y_euribor6m_same_day_fixing.json",
        "list_key": "bonds",
        "ql_pricer": "price_floating_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["FRN", "zero fixing days", "same-day fixing",
                      "Euribor6M"],
    },
    {
        "id": "frn_eur_5y_amortizing_linear",
        "product": "floating_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y amortizing FRN, Euribor 6M + 50bp (1m to 0.2m linear)",
        "description": (
            "Amortizing floating-rate note: semiannual Euribor 6M + 50bp "
            "coupons on an outstanding notional that steps down linearly from "
            "1m to 0.2m over five years, with principal redeemed alongside the "
            "coupons. The 50bp margin makes the price profile-dependent (a par "
            "floater is notional-invariant at zero spread), so the case truly "
            "exercises the amortization. Priced as a QuantLib "
            "AmortizingFloatingRateBond with the same zero-vol Black coupon "
            "pricer as the constant floater."
        ),
        "request": "bonds/frn_eur_5y_amortizing_linear.json",
        "list_key": "bonds",
        "ql_pricer": "price_amortizing_floating_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["amortizing FRN", "per-period notionals", "Euribor6M",
                      "coupon spread +50bp", "semiannual coupons"],
    },
    # ------------------------------------------------------------------
    # FRA — forward rate agreements
    # ------------------------------------------------------------------
    {
        "id": "fra_eur_3x6_long_strike_below_forward",
        "product": "fra",
        "family": "FRA",
        "title": "EUR 3x6 long FRA, strike below the forward",
        "description": (
            "Baseline FRA: buy (go long) the 3x6 period on Euribor 3M at a "
            "2.75% strike against a ~3.13% implied forward, on 1m notional. "
            "Accrues 2025-04-17 to 2025-07-17 (spot+3M, TARGET-adjusted), "
            "so the long side locks a below-market rate and the NPV is "
            "positive. Deposit-bootstrapped upward-sloping curve used for "
            "both projection and discounting."
        ),
        "request": "fra/fra_eur_3x6_long_strike_below_forward.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long", "3x6", "Euribor3M", "strike below forward",
                      "positive NPV", "single curve"],
    },
    {
        "id": "fra_eur_3x6_short_strike_below_forward",
        "product": "fra",
        "family": "FRA",
        "title": "EUR 3x6 short FRA, same trade sold",
        "description": (
            "The sold side of the baseline trade: short the same 3x6 "
            "Euribor 3M FRA at 2.75%. Everything else is identical, so the "
            "NPV is the exact negative of the long case, pinning the "
            "position-type sign convention end to end."
        ),
        "request": "fra/fra_eur_3x6_short_strike_below_forward.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["short", "3x6", "Euribor3M", "sign flip",
                      "negative NPV"],
    },
    {
        "id": "fra_eur_1x4_long_euribor3m",
        "product": "fra",
        "family": "FRA",
        "title": "EUR 1x4 long FRA, front of the curve",
        "description": (
            "Short-dated 1x4 FRA on Euribor 3M struck at 3.00%, accruing "
            "2025-02-17 to 2025-05-19 (the 3M anniversary lands on a "
            "Saturday and rolls Modified Following to Monday). The nearest "
            "quoted FRA period, dominated by the curve's 1M-3M deposits."
        ),
        "request": "fra/fra_eur_1x4_long_euribor3m.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long", "1x4", "Euribor3M", "curve short end",
                      "weekend-rolled maturity"],
    },
    {
        "id": "fra_eur_6x9_long_strike_above_forward",
        "product": "fra",
        "family": "FRA",
        "title": "EUR 6x9 long FRA, strike above the forward",
        "description": (
            "Mid-curve 6x9 FRA on Euribor 3M struck at 3.60%, well above "
            "the ~3.24% implied forward, so the long side is locking an "
            "above-market rate and the NPV is clearly negative. Accrues "
            "2025-07-17 to 2025-10-17."
        ),
        "request": "fra/fra_eur_6x9_long_strike_above_forward.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long", "6x9", "Euribor3M", "strike above forward",
                      "negative NPV"],
    },
    {
        "id": "fra_eur_9x12_long_euribor3m",
        "product": "fra",
        "family": "FRA",
        "title": "EUR 9x12 long FRA, furthest standard period",
        "description": (
            "9x12 FRA on Euribor 3M struck at 3.30%, accruing 2025-10-17 to "
            "2026-01-19 — the furthest of the standard quarterly FRA strip, "
            "priced off the 9M-1Y segment of the deposit curve."
        ),
        "request": "fra/fra_eur_9x12_long_euribor3m.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long", "9x12", "Euribor3M", "curve 9M-1Y segment"],
    },
    {
        "id": "fra_eur_6x12_long_euribor6m",
        "product": "fra",
        "family": "FRA",
        "title": "EUR 6x12 long FRA on Euribor 6M",
        "description": (
            "6x12 FRA whose underlying is Euribor 6M instead of the 3M "
            "index: a single 6-month accrual period from 2025-07-17 to "
            "2026-01-19, struck at 3.20%. Exercises resolving a 6M IndexDef "
            "and the longer accrual fraction in the FRA payoff."
        ),
        "request": "fra/fra_eur_6x12_long_euribor6m.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long", "6x12", "Euribor6M", "index tenor variation",
                      "6M accrual period"],
    },
    {
        "id": "fra_eur_3x6_long_at_forward",
        "product": "fra",
        "family": "FRA",
        "title": "EUR 3x6 long FRA struck at the forward (NPV ~ 0)",
        "description": (
            "The baseline 3x6 trade struck at the curve's own implied "
            "forward (3.1319%), so the FRA is at market and the NPV is "
            "within a few cents of zero — the fair-value edge case where "
            "any sign or day-count slip on either side shows up immediately."
        ),
        "request": "fra/fra_eur_3x6_long_at_forward.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long", "3x6", "at-the-money strike", "NPV near zero",
                      "Euribor3M"],
    },
    {
        "id": "fra_gbp_3x6_long_act365f_same_day_fixing",
        "product": "fra",
        "family": "FRA",
        "title": "GBP 3x6 long FRA, Act/365F, same-day fixing",
        "description": (
            "GBP-market-style 3x6 FRA: the index fixes same-day "
            "(0 fixing days) on the UnitedKingdom calendar and accrues "
            "Act/365F instead of the euro-market Act/360, struck at 4.25% "
            "against a mildly inverted GBP deposit curve. Accrues "
            "2025-04-15 to 2025-07-15."
        ),
        "request": "fra/fra_gbp_3x6_long_act365f_same_day_fixing.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long", "3x6", "GBP", "UnitedKingdom calendar",
                      "Act/365F index day count", "zero fixing days",
                      "inverted curve"],
    },
    {
        "id": "fra_eur_3x6_long_ois_discounted",
        "product": "fra",
        "family": "FRA",
        "title": "EUR 3x6 long FRA, OIS-discounted (multicurve)",
        "description": (
            "The baseline 3x6 Euribor 3M FRA priced multicurve: the forward "
            "projects off the Euribor deposit curve while the payoff "
            "discounts on a separate, lower ESTR-style curve. Exercises "
            "discounting_curve != forwarding_curve on the FRA endpoint."
        ),
        "request": "fra/fra_eur_3x6_long_ois_discounted.json",
        "list_key": "fras",
        "ql_pricer": "price_fra_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long", "3x6", "multicurve", "OIS discounting",
                      "separate projection curve", "Euribor3M"],
    },

    # ------------------------------------------------------------------
    # Cap/Floor — caps and floors on IBOR legs, constant optionlet vols
    # ------------------------------------------------------------------
    {
        "id": "cap_eur_5y_atm_quarterly_euribor3m",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y cap on Euribor 3M, struck near the money",
        "description": (
            "Baseline interest rate cap: quarterly caplets on Euribor 3M "
            "struck at 3.10%, right at the curve's 5Y par level, on 1m "
            "notional (TARGET, Act/360, Modified Following). Priced with "
            "the Black engine on a flat 20% lognormal optionlet vol, "
            "projected and discounted on one deposit+swap curve."
        ),
        "request": "cap_floor/cap_eur_5y_atm_quarterly_euribor3m.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["cap", "near-the-money strike", "Euribor3M",
                      "quarterly caplets", "Black lognormal 20%",
                      "single curve"],
    },
    {
        "id": "collar_eur_5y_cap_4pct_floor_2pct_euribor3m",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y collar on Euribor 3M (long 4% cap, short 2% floor)",
        "description": (
            "The baseline 5Y quarterly Euribor 3M leg collared between a "
            "4.00% cap (long) and a 2.00% floor (short) on 1m notional, "
            "Black engine on the flat 20% lognormal optionlet vol, single "
            "curve. Exercises the Collar type (`strike` is the cap strike, "
            "`floor_strike` the floor's): the NPV is the 4% cap's minus the "
            "2% floor's, and the two legs nearly offset around the ~3.1% "
            "forwards."
        ),
        "request": "cap_floor/collar_eur_5y_cap_4pct_floor_2pct_euribor3m.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["collar", "long cap short floor", "floor_strike",
                      "Euribor3M", "quarterly", "Black lognormal 20%"],
    },
    {
        "id": "cap_eur_5y_itm_strike_2pct",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y cap struck at 2%, deep in the money",
        "description": (
            "The baseline 5Y quarterly Euribor 3M cap struck at 2.00%, "
            "well below the ~3.1% forwards, so nearly every caplet is in "
            "the money and the premium is dominated by intrinsic value. "
            "Pins the high-NPV end of the strike spectrum."
        ),
        "request": "cap_floor/cap_eur_5y_itm_strike_2pct.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["cap", "in-the-money strike", "intrinsic-dominated",
                      "Euribor3M", "Black lognormal 20%"],
    },
    {
        "id": "cap_eur_5y_otm_strike_5pct",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y cap struck at 5%, out of the money",
        "description": (
            "The baseline 5Y quarterly Euribor 3M cap struck at 5.00%, "
            "far above the ~3.1% forwards, so the premium is pure time "
            "value and small relative to notional. Pins the low-NPV tail "
            "where a vol or day-count slip is proportionally largest."
        ),
        "request": "cap_floor/cap_eur_5y_otm_strike_5pct.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["cap", "out-of-the-money strike", "time-value only",
                      "Euribor3M", "Black lognormal 20%"],
    },
    {
        "id": "floor_eur_5y_itm_strike_4pct",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y floor struck at 4%, in the money",
        "description": (
            "5Y quarterly floor on Euribor 3M struck at 4.00%, well above "
            "the ~3.1% forwards, so the floorlets pay in most scenarios — "
            "the classic minimum-yield guarantee a floating-rate investor "
            "buys. Exercises the Floor instrument type on the same market "
            "data as the cap cases."
        ),
        "request": "cap_floor/floor_eur_5y_itm_strike_4pct.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["floor", "in-the-money strike", "Euribor3M",
                      "quarterly floorlets", "Black lognormal 20%"],
    },
    {
        "id": "floor_eur_5y_otm_strike_2pct",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y floor struck at 2%, out of the money",
        "description": (
            "5Y quarterly floor on Euribor 3M struck at 2.00%, well below "
            "the forwards, so it is cheap disaster protection against "
            "rates collapsing. Together with the 4% floor it brackets the "
            "floor moneyness spectrum."
        ),
        "request": "cap_floor/floor_eur_5y_otm_strike_2pct.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["floor", "out-of-the-money strike", "Euribor3M",
                      "Black lognormal 20%"],
    },
    {
        "id": "cap_eur_5y_bachelier_normal_vol_80bp",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y cap on normal (Bachelier) vols, 80bp",
        "description": (
            "The baseline 5Y quarterly Euribor 3M cap quoted the "
            "post-2015 market way: a flat 80bp normal (Bachelier) "
            "optionlet vol priced with the Bachelier engine instead of "
            "Black. Exercises the Normal volatility type and the "
            "model/vol-type pairing end to end."
        ),
        "request": "cap_floor/cap_eur_5y_bachelier_normal_vol_80bp.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["cap", "Bachelier engine", "normal vol 80bp",
                      "Euribor3M", "vol-type variation"],
    },
    {
        "id": "cap_eur_5y_shifted_black_displacement_2pct",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y cap on shifted-lognormal vols (2% shift)",
        "description": (
            "The baseline 5Y quarterly Euribor 3M cap priced with the "
            "shifted Black model: a flat 15% shifted-lognormal optionlet "
            "vol with a 2% displacement, the standard quoting convention "
            "from the negative-rate era. Exercises the ShiftedLognormal "
            "vol type and a non-zero displacement flowing into the Black "
            "engine."
        ),
        "request": "cap_floor/cap_eur_5y_shifted_black_displacement_2pct.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["cap", "shifted Black", "displacement 2%",
                      "shifted-lognormal vol 15%", "Euribor3M"],
    },
    {
        "id": "cap_eur_10y_euribor6m_semiannual",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 10Y cap on Euribor 6M, semiannual",
        "description": (
            "Long-dated 10Y cap with semiannual caplets on Euribor 6M "
            "struck at 3.50%, priced out to the curve's 10Y par quote. "
            "Exercises the 6M index tenor, a semiannual caplet schedule "
            "and 20 caplets across the full curve."
        ),
        "request": "cap_floor/cap_eur_10y_euribor6m_semiannual.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["cap", "10Y maturity", "Euribor6M",
                      "semiannual caplets", "index tenor variation"],
    },
    {
        "id": "floor_eur_2y_act365f_vol_30pct",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 2Y floor, Act/365F accrual, 30% vol",
        "description": (
            "Short-dated 2Y quarterly floor on Euribor 3M struck at "
            "3.00%, accruing Act/365F at the trade level while the index "
            "stays on its market-standard Act/360, priced on a higher "
            "30% lognormal vol. Exercises the trade-level payment day "
            "count independently of the index convention, a second vol "
            "level and the curve's short end."
        ),
        "request": "cap_floor/floor_eur_2y_act365f_vol_30pct.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["floor", "2Y maturity", "Act/365F accrual",
                      "index day count mismatch", "lognormal vol 30%",
                      "Euribor3M"],
    },
    {
        "id": "cap_eur_5y_euribor6m_ois_discounted_multicurve",
        "product": "cap_floor",
        "family": "Cap/Floor",
        "title": "EUR 5Y cap, OIS-discounted (multicurve)",
        "description": (
            "Post-2008 multicurve setup on a cap: semiannual Euribor 6M "
            "caplets struck at 3.20% project off a deposit+swap Euribor "
            "curve while the premium discounts on a separate, lower ESTR "
            "OIS curve. Exercises discounting_curve != forwarding_curve "
            "on the cap/floor endpoint."
        ),
        "request": "cap_floor/cap_eur_5y_euribor6m_ois_discounted_multicurve.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["cap", "multicurve", "OIS discounting",
                      "separate projection curve", "Euribor6M",
                      "semiannual caplets"],
    },

    # ------------------------------------------------------------------
    # Swaption — options on vanilla and OIS swaps
    # ------------------------------------------------------------------
    {
        "id": "swpt_eur_1y5y_payer_near_atm_physical",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y payer swaption, struck near the money, physical",
        "description": (
            "Baseline European swaption: the right to pay 3.10% fixed "
            "(annual, 30/360) vs Euribor 6M on 1m notional for 5 years, "
            "exercisable in one year, physically settled. The strike sits "
            "just below the ~3.16% forward par rate, so the option is close "
            "to at the money. Priced with the Black engine on a flat 20% "
            "lognormal vol, one deposit+swap curve for projection and "
            "discounting."
        ),
        "request": "swaption/swpt_eur_1y5y_payer_near_atm_physical.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "1Y into 5Y",
                      "near-the-money strike", "physical settlement",
                      "Black lognormal 20%", "single curve"],
    },
    {
        "id": "swpt_eur_1y5y_receiver_near_atm",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y receiver swaption, same strike",
        "description": (
            "The receiver twin of the baseline trade: the right to receive "
            "3.10% fixed for 5 years, exercisable in one year. With the "
            "strike below the ~3.16% forward the receiver is slightly out "
            "of the money, so its premium sits below the payer's — pinning "
            "the payer/receiver option-type flag end to end."
        ),
        "request": "swaption/swpt_eur_1y5y_receiver_near_atm.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "receiver", "1Y into 5Y",
                      "option-type flip", "Black lognormal 20%"],
    },
    {
        "id": "swpt_eur_1y5y_payer_itm_strike_2pct",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y payer swaption struck at 2%, deep in the money",
        "description": (
            "The baseline 1Y5Y payer struck at 2.00%, more than 100bp below "
            "the ~3.16% forward, so exercise is close to certain and the "
            "premium is dominated by the intrinsic value of paying "
            "below-market fixed. Pins the high-premium end of the strike "
            "spectrum."
        ),
        "request": "swaption/swpt_eur_1y5y_payer_itm_strike_2pct.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "in-the-money strike",
                      "intrinsic-dominated", "Black lognormal 20%"],
    },
    {
        "id": "swpt_eur_1y5y_payer_otm_strike_4_5pct",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y payer swaption struck at 4.5%, out of the money",
        "description": (
            "The baseline 1Y5Y payer struck at 4.50%, well above the ~3.16% "
            "forward, so the premium is pure time value and small relative "
            "to notional — the tail where a vol or day-count slip is "
            "proportionally largest."
        ),
        "request": "swaption/swpt_eur_1y5y_payer_otm_strike_4_5pct.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "out-of-the-money strike",
                      "time-value only", "Black lognormal 20%"],
    },
    {
        "id": "swpt_eur_5y5y_payer",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 5Y5Y payer swaption, long expiry",
        "description": (
            "The classic 5Y-into-5Y structure: a payer swaption struck at "
            "3.30% (about 12bp below the ~3.42% forward) exercisable in "
            "five years into a 5Y swap. Exercises a long option expiry and "
            "the curve segment out to 10 years."
        ),
        "request": "swaption/swpt_eur_5y5y_payer.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "5Y into 5Y", "long expiry",
                      "Black lognormal 20%"],
    },
    {
        "id": "swpt_eur_2y10y_payer",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 2Y10Y payer swaption, long underlying",
        "description": (
            "A 2Y option into a 10Y swap struck at 3.30%, right at the "
            "~3.35% forward, on a curve bootstrapped out to the 15Y par "
            "quote. Exercises a long underlying tenor (20 semiannual "
            "floating coupons after exercise) and the 12-year curve "
            "horizon."
        ),
        "request": "swaption/swpt_eur_2y10y_payer.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "2Y into 10Y",
                      "long underlying tenor", "Black lognormal 20%"],
    },
    {
        "id": "swpt_eur_1y5y_payer_cash_par_yield",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y payer swaption, cash-settled (par-yield annuity)",
        "description": (
            "The baseline 1Y5Y payer settled in cash under the classic "
            "pre-2019 EUR convention: the payoff is the swap rate "
            "difference times a par-yield cash annuity instead of the "
            "curve-discounted swap annuity, so the premium differs "
            "measurably from the physical case. Exercises "
            "settlement_type=Cash with settlement_method=ParYieldCurve."
        ),
        "request": "swaption/swpt_eur_1y5y_payer_cash_par_yield.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "cash settlement",
                      "ParYieldCurve annuity", "Black lognormal 20%"],
    },
    {
        "id": "swpt_eur_1y5y_payer_bachelier_normal_80bp",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y payer swaption on normal (Bachelier) vols, 80bp",
        "description": (
            "The baseline 1Y5Y payer quoted the post-2015 market way: a "
            "flat 80bp normal (Bachelier) vol priced with the Bachelier "
            "engine instead of Black. Exercises the Normal volatility type "
            "and the model/vol-type pairing on the swaption endpoint."
        ),
        "request": "swaption/swpt_eur_1y5y_payer_bachelier_normal_80bp.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "Bachelier engine",
                      "normal vol 80bp", "vol-type variation"],
    },
    {
        "id": "swpt_eur_1y5y_payer_shifted_black_2pct",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y payer swaption on shifted-lognormal vols (2% shift)",
        "description": (
            "The baseline 1Y5Y payer priced with the shifted Black model: "
            "a flat 15% shifted-lognormal vol with a 2% displacement, the "
            "standard quoting convention from the negative-rate era. "
            "Exercises the ShiftedLognormal vol type and a non-zero "
            "displacement flowing through the swaption Black engine."
        ),
        "request": "swaption/swpt_eur_1y5y_payer_shifted_black_2pct.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "shifted Black",
                      "displacement 2%", "shifted-lognormal vol 15%"],
    },
    {
        "id": "swpt_eur_1y5y_payer_atm_matrix_vol",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y payer swaption on an ATM vol matrix",
        "description": (
            "The baseline 1Y5Y payer priced off a 3x3 ATM lognormal vol "
            "matrix (expiries 1Y/2Y/5Y x tenors 2Y/7Y/10Y, 18-22%) instead "
            "of a single constant vol. The trade's ~5Y swap length falls "
            "between the 2Y and 7Y tenor pillars, so the priced vol is a "
            "genuine surface interpolation, not a grid-node read. "
            "Exercises the matrix vol input end to end."
        ),
        "request": "swaption/swpt_eur_1y5y_payer_atm_matrix_vol.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "ATM vol matrix 3x3",
                      "surface interpolation", "Black engine"],
    },
    {
        "id": "swpt_eur_ois_1y5y_payer_estr",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR 1Y5Y payer swaption on an ESTR OIS underlying",
        "description": (
            "A European payer swaption whose underlying is a 5Y ESTR OIS "
            "(annual fixed Act/360 at 2.65%, close to the ~2.70% forward, "
            "vs daily-compounded ESTR), on a curve bootstrapped from OIS "
            "par quotes. Cash-settled par-yield, priced with the Bachelier "
            "engine on a 70bp normal vol — the post-LIBOR market-standard "
            "combination. Exercises the OIS underlying type."
        ),
        "request": "swaption/swpt_eur_ois_1y5y_payer_estr.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "payer", "OIS underlying",
                      "ESTR compounded", "Bachelier engine",
                      "normal vol 70bp", "cash settlement"],
    },
    {
        "id": "swpt_eur_bermudan_3ex_into_5y_hw_explicit",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR Bermudan payer swaption, 3 annual exercises, Hull-White",
        "description": (
            "Bermudan payer swaption on the 5Y underlying (3.10% fixed vs "
            "Euribor 6M) exercisable on three annual dates (2026/2027/"
            "2028), priced on a Hull-White one-factor lattice with "
            "explicit parameters (a=0.03, sigma=0.01, 100 tree steps) on "
            "both sides. Exercises the Bermudan exercise schedule and the "
            "tree engine."
        ),
        "request": "swaption/swpt_eur_bermudan_3ex_into_5y_hw_explicit.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["Bermudan", "payer", "3 exercise dates",
                      "Hull-White explicit", "tree engine 100 steps"],
    },
    {
        "id": "swpt_eur_american_2y_window_hw_explicit",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR American payer swaption, 2Y exercise window, Hull-White",
        "description": (
            "American payer swaption exercisable continuously from the "
            "valuation date until January 2027 into a 5Y swap paying 3.10% "
            "fixed, priced on the same explicit-parameter Hull-White "
            "lattice (a=0.03, sigma=0.01, 100 steps). Exercises the "
            "American exercise window, which both sides anchor at the "
            "evaluation date."
        ),
        "request": "swaption/swpt_eur_american_2y_window_hw_explicit.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["American", "payer", "2Y exercise window",
                      "Hull-White explicit", "tree engine 100 steps"],
    },
    {
        "id": "swpt_eur_bermudan_3ex_into_5y_hw_explicit_fwd_basis_20bp",
        "product": "swaption",
        "family": "Swaption",
        "title": "EUR Bermudan payer swaption, Hull-White, Euribor projected 20bp over discount",
        "description": (
            "The 3-exercise Bermudan above with the Euribor 6M leg projected "
            "on its own forwarding curve (the discount curve's helpers quoted "
            "20bp higher). A forwarding curve other than the discount curve "
            "switches Hull-White to QuantLib's FdHullWhiteSwaptionEngine (100 "
            "time steps = lattice_steps, 100 short-rate points), which "
            "discounts on the model's curve and projects the index on its "
            "own; the tree would value the floating leg off the discount "
            "curve. The basis adds about 4,470 to the single-curve price."
        ),
        "request": "swaption/swpt_eur_bermudan_3ex_into_5y_hw_explicit_fwd_basis_20bp.json",
        "list_key": "swaptions",
        "ql_pricer": "price_swaption_ql",
        "tolerance": HW_FD_TOLERANCE,
        "differs_from": "swpt_eur_bermudan_3ex_into_5y_hw_explicit",
        "min_twin_gap": 1000.0,
        "exercises": ["Bermudan", "payer", "Hull-White explicit",
                      "forwarding curve != discount curve",
                      "FdHullWhiteSwaptionEngine", "20bp basis"],
    },

    # ------------------------------------------------------------------
    # CDS — credit default swaps (LogLinear credit-curve bootstrap only;
    # the server rejects every other credit-curve interpolator)
    # ------------------------------------------------------------------
    {
        "id": "cds_eur_5y_buyer_100bp_spread_curve",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 5Y CDS, buy protection at 100bp, par-spread curve",
        "description": (
            "Baseline single-name CDS: buy protection on 10m notional "
            "paying a 100bp running coupon (quarterly, Act/360, "
            "TwentiethIMM grid, TARGET). The credit curve is bootstrapped "
            "from par spread quotes (1Y 80bp to 10Y 130bp, 40% recovery, "
            "LogLinear survival) on a deposit+swap discount curve; the 5Y "
            "par spread of ~110bp sits above the coupon, so the protection "
            "buyer's NPV is positive. MidPoint engine."
        ),
        "request": "cds/cds_eur_5y_buyer_100bp_spread_curve.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "100bp running coupon",
                      "par-spread bootstrap", "recovery 40%",
                      "MidPoint engine", "IMM grid"],
    },
    {
        "id": "cds_eur_5y_seller_100bp_spread_curve",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 5Y CDS, same trade selling protection",
        "description": (
            "The sold side of the baseline trade: sell protection on the "
            "same 5Y 100bp contract against the same par-spread credit "
            "curve. Everything else is identical, so the NPV is the exact "
            "negative of the buy case, pinning the protection-side sign "
            "convention end to end."
        ),
        "request": "cds/cds_eur_5y_seller_100bp_spread_curve.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["sell protection", "sign flip",
                      "100bp running coupon", "par-spread bootstrap"],
    },
    {
        "id": "cds_eur_5y_buyer_500bp_running_coupon",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 5Y CDS at the 500bp standard coupon",
        "description": (
            "The baseline trade paying the high standard coupon: 500bp "
            "running against a curve whose 5Y par spread is ~110bp, so the "
            "premium leg dwarfs the protection leg and the buyer's NPV is "
            "deeply negative (about -1.8m on 10m). In the market this "
            "contract would trade with a large upfront paid to the buyer; "
            "here the coupon is deliberately left unbalanced to pin the "
            "premium-leg scaling."
        ),
        "request": "cds/cds_eur_5y_buyer_500bp_running_coupon.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "500bp standard coupon",
                      "premium-leg dominated", "negative NPV"],
    },
    {
        "id": "cds_eur_5y_buyer_100bp_upfront_2pct",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 5Y CDS with a 2% upfront payment",
        "description": (
            "The baseline 100bp trade with a trade-level upfront: the "
            "protection buyer also pays 2% of notional (200k) settling on "
            "2025-01-20. Exercises the upfront-bearing instrument "
            "constructor and the upfront date on the wire — the NPV drops "
            "by roughly the upfront amount relative to the baseline case."
        ),
        "request": "cds/cds_eur_5y_buyer_100bp_upfront_2pct.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "upfront 2%", "upfront date",
                      "100bp running coupon"],
    },
    {
        "id": "cds_eur_5y_buyer_flat_hazard_2pct",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 5Y CDS on a flat 2% hazard rate",
        "description": (
            "The baseline trade priced on a flat-hazard-rate credit curve "
            "instead of a bootstrapped one: a constant 2% default "
            "intensity (Act/365F) with 40% recovery implies an expected "
            "loss rate of ~120bp/yr against the 100bp coupon, so the "
            "buyer's NPV is positive. Exercises the flat-hazard branch of "
            "the credit-curve build (no quotes on the wire)."
        ),
        "request": "cds/cds_eur_5y_buyer_flat_hazard_2pct.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "flat hazard rate 2%",
                      "no credit quotes", "recovery 40%"],
    },
    {
        "id": "cds_eur_5y_buyer_recovery_20pct",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 5Y CDS with 20% recovery (distressed-debt assumption)",
        "description": (
            "The baseline trade with the recovery assumption dropped from "
            "40% to 20%, as quoted for subordinated or distressed names. "
            "Recovery enters twice — the par-spread bootstrap and the "
            "pricing engine — and because the same par quotes re-anchor "
            "the curve, the NPV moves only second-order vs the 40% case; "
            "the case pins that both sides apply the same recovery in "
            "both places."
        ),
        "request": "cds/cds_eur_5y_buyer_recovery_20pct.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "recovery 20%",
                      "recovery in bootstrap and engine"],
    },
    {
        "id": "cds_eur_3y_buyer_100bp_spread_curve",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 3Y CDS, coupon above the short-end par spread",
        "description": (
            "A 3Y contract on the baseline curve: the interpolated 3Y par "
            "spread (~92bp) sits below the 100bp coupon, so unlike the 5Y "
            "case the protection buyer's NPV is negative. Exercises a "
            "shorter maturity and the front end of the credit curve, where "
            "the 1Y 80bp quote dominates."
        ),
        "request": "cds/cds_eur_3y_buyer_100bp_spread_curve.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "3Y maturity",
                      "credit curve short end", "negative NPV"],
    },
    {
        "id": "cds_eur_10y_buyer_100bp_spread_curve",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 10Y CDS, long-dated protection",
        "description": (
            "A 10Y contract on the baseline curve, priced out to the 10Y "
            "130bp par-spread pillar with the discount curve bootstrapped "
            "to its 12Y swap quote. The wide long-end spreads against the "
            "100bp coupon make the buyer's NPV strongly positive. "
            "Exercises the long end of both the credit and discount "
            "curves (~40 quarterly coupons)."
        ),
        "request": "cds/cds_eur_10y_buyer_100bp_spread_curve.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "10Y maturity",
                      "credit curve long end", "long-dated discounting"],
    },
    {
        "id": "cds_eur_5y_buyer_isda_engine",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 5Y CDS priced with the ISDA standard-model engine",
        "description": (
            "The baseline trade priced with the ISDA engine instead of "
            "MidPoint, with the standard settings (Taylor numerical fix, "
            "half-day accrual bias, piecewise forwards, settlement-date "
            "flows included) and the curve helpers also built in ISDA "
            "mode. The premium differs measurably from the MidPoint case "
            "on the same market data, pinning the engine selection end to "
            "end."
        ),
        "request": "cds/cds_eur_5y_buyer_isda_engine.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "ISDA engine",
                      "ISDA helper model", "standard ISDA settings"],
    },
    {
        "id": "cds_eur_5y_buyer_semiannual_act365f",
        "product": "cds",
        "family": "CDS",
        "title": "EUR 5Y CDS, old-style semiannual Act/365F premium leg",
        "description": (
            "A pre-big-bang style contract: the 100bp premium accrues "
            "semiannually on Act/365F with a Forward-generated schedule "
            "from the trade date instead of the quarterly Act/360 "
            "TwentiethIMM grid. Exercises the premium-leg frequency, day "
            "count and date-generation fields independently of the "
            "market-standard conventions."
        ),
        "request": "cds/cds_eur_5y_buyer_semiannual_act365f.json",
        "list_key": "cds_list",
        "ql_pricer": "price_cds_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["buy protection", "semiannual premium leg",
                      "Act/365F accrual", "Forward date generation",
                      "non-IMM schedule"],
    },

    # ------------------------------------------------------------------
    # Curves — /bootstrap-curves sampled series (compare="series": every
    # grid point of every returned series is checked element-wise against
    # an independently bootstrapped QuantLib curve, tolerance 1e-9)
    # ------------------------------------------------------------------
    {
        "id": "curves_eur_depo_swap_df_zero_tenor_grid",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR deposit+swap curve: discount factors and zero rates",
        "description": (
            "Baseline curve query: a EUR curve bootstrapped from 1M/3M/6M "
            "deposits and 1Y-10Y par swaps (LogLinear discount) sampled at "
            "ten market tenors (1W to 10Y, TARGET Modified Following) for "
            "both discount factors and continuously compounded zero rates "
            "on the curve's own Act/365F day counter."
        ),
        "request": "curves/curves_eur_depo_swap_df_zero_tenor_grid.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["deposit+swap bootstrap", "LogLinear discount",
                      "discount factors", "zero rates continuous",
                      "tenor grid", "TARGET"],
    },
    {
        "id": "curves_eur_depo_swap_zero_act360_compounded_semiannual",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR curve zero rates re-expressed Act/360, semiannual",
        "description": (
            "The baseline curve's zero rates re-quoted under non-default "
            "conventions: use_curve_day_counter=false with an Act/360 day "
            "counter and semiannually compounded rates instead of the "
            "curve-day-counter continuous default. Exercises the zero-query "
            "day-count/compounding/frequency overrides end to end."
        ),
        "request": "curves/curves_eur_depo_swap_zero_act360_compounded_semiannual.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["zero rates", "day-count override Act/360",
                      "Compounded/Semiannual", "quote-convention conversion"],
    },
    {
        "id": "curves_eur_depo_swap_fwd_3m_period",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR curve 3M period forward rates",
        "description": (
            "Simple-compounded 3-month forward rates F(d, d+3M) off the "
            "baseline curve at twelve grid tenors from 1M to 9Y, with the "
            "3M advance done on the grid's TARGET Modified Following "
            "calendar — the forward strip a money-market desk reads off a "
            "curve. Exercises the Period forward type and the tenor "
            "advance."
        ),
        "request": "curves/curves_eur_depo_swap_fwd_3m_period.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["forward rates", "Period 3M", "Simple compounding",
                      "grid-calendar advance"],
    },
    {
        "id": "curves_eur_depo_swap_fwd_instantaneous_plain_grid",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR curve instantaneous forwards, calendar-less grid",
        "description": (
            "Approximated instantaneous forwards (1-day period, continuous "
            "compounding) on a tenor grid that names no calendar, so grid "
            "dates are plain reference-date + tenor arithmetic (some land "
            "on weekends). Exercises the Instantaneous forward type, the "
            "1-day epsilon and the no-calendar grid branch."
        ),
        "request": "curves/curves_eur_depo_swap_fwd_instantaneous_plain_grid.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["forward rates", "Instantaneous 1D epsilon",
                      "Continuous compounding", "calendar-less tenor grid"],
    },
    {
        "id": "curves_eur_ois_estr_df_zero_tenor_grid",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR ESTR OIS curve: discount factors and zero rates",
        "description": (
            "An ESTR OIS curve bootstrapped from 1Y/2Y/5Y/10Y OIS par "
            "quotes (daily-compounded overnight index, LogLinear discount) "
            "sampled for discount factors and continuous zero rates at "
            "eight tenors. Exercises OIS-helper bootstrapping through the "
            "curve-sampling endpoint."
        ),
        "request": "curves/curves_eur_ois_estr_df_zero_tenor_grid.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["OIS bootstrap", "ESTR", "discount factors",
                      "zero rates continuous", "inverted short end"],
    },
    {
        "id": "curves_usd_ois_sofr_paylag2_df_zero_long_end",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD SOFR OIS curve with 2-day payment lag, long end to 40Y",
        "description": (
            "A SOFR OIS curve bootstrapped from fourteen par quotes (1M to "
            "40Y) with the market-standard 2-business-day payment lag on "
            "every helper, sampled for discount factors and continuous zero "
            "rates out to 40Y and compared to a QuantLib reference built "
            "with the same lag. Payment lag shifts every coupon's payment "
            "date, so a curve built without it drifts at the long end — see "
            "the payment-lag-0 twin case for the measured gap."
        ),
        "request": "curves/curves_usd_ois_sofr_paylag2_df_zero_long_end.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["OIS bootstrap", "SOFR", "payment_lag 2",
                      "long end 40Y", "discount factors",
                      "zero rates continuous"],
    },
    {
        "id": "curves_eur_usd_collateral_fxswap_short_end",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR discount curve collateralised in USD, from FX swap points",
        "description": (
            "A USD-collateralised EUR discount curve bootstrapped from EUR/USD "
            "FX swap points (1W/1M/3M/6M/1Y) given the EUR/USD spot (T+2 on the "
            "joint TARGET + US settlement calendar) and a USD SOFR OIS "
            "discount curve, sampled for discount factors and continuous zero "
            "rates at six tenors including an off-pillar 9M point. The FX "
            "curve is listed before its collateral curve on the wire; the "
            "engine orders the bootstrap by the collateral_curve reference. "
            "Reference: QuantLib FxSwapRateHelper on the same inputs."
        ),
        "request": "curves/curves_eur_usd_collateral_fxswap_short_end.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["FxSwapHelper", "FX spot market data", "joint calendar",
                      "collateral curve dependency", "discount factors",
                      "zero rates continuous"],
    },
    {
        "id": "curves_eur_usd_collateral_fxswap_short_end_quote_id",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR discount curve collateralised in USD, FX points and spot by quote_id",
        "description": (
            "The same USD-collateralised EUR curve with every FX swap point "
            "and the EUR/USD spot carried in pricing.quotes and referenced by "
            "quote_id (the points as Curve quotes, the spot as an Fx quote that "
            "the rate bump never shifts). Must sample identically to the "
            "inline twin."
        ),
        "request": "curves/curves_eur_usd_collateral_fxswap_short_end_quote_id.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["FxSwapHelper", "quote_id pillars", "Fx quote type",
                      "FX spot market data", "discount factors",
                      "zero rates continuous"],
    },
    {
        "id": "curves_eur_usd_collateral_full",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR discount curve collateralised in USD: FX swaps + cross-currency basis",
        "description": (
            "The classic collateral-adjusted EUR discount curve: short end "
            "from EUR/USD FX swap points (1W/1M/3M/6M/1Y), long end from "
            "constant-notional EUR/USD basis swaps (2Y/3Y/5Y/10Y, ESTR vs "
            "SOFR compounded quarterly, negative basis on the EUR leg) given "
            "the EUR/USD spot, a EUR ESTR OIS curve (the EUR leg's "
            "forwarding curve) and a USD SOFR OIS curve (the USD leg's "
            "forwarding and discount curve), sampled for discount factors and "
            "continuous zero rates at twelve tenors including off-pillar 18M, "
            "4Y and 7Y points. The collateral-adjusted curve is listed before "
            "both curves it depends on; the engine orders the bootstrap by "
            "the references. Reference: QuantLib FxSwapRateHelper + "
            "ConstNotionalCrossCurrencyBasisSwapRateHelper on the same inputs."
        ),
        "request": "curves/curves_eur_usd_collateral_full.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["CrossCcyBasisHelper", "FxSwapHelper", "overnight legs",
                      "payment_frequency", "FX spot market data",
                      "forwarding curve dependency", "collateral curve dependency",
                      "discount factors", "zero rates continuous"],
    },
    {
        "id": "curves_eur_usd_collateral_full_quote_id",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR discount curve collateralised in USD, every quote by quote_id",
        "description": (
            "The same collateral-adjusted EUR curve with every FX swap point, "
            "every basis spread and the EUR/USD spot carried in "
            "pricing.quotes and referenced by quote_id (points and spreads as "
            "Curve quotes, the spot as an Fx quote that the rate bump never "
            "shifts). Must sample identically to the inline twin."
        ),
        "request": "curves/curves_eur_usd_collateral_full_quote_id.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["CrossCcyBasisHelper", "FxSwapHelper", "quote_id pillars",
                      "Fx quote type", "discount factors", "zero rates continuous"],
    },
    {
        "id": "curves_usd_ois_sofr_paylag0_df_zero_long_end",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD SOFR OIS curve with zero payment lag (divergence twin)",
        "description": (
            "The identical SOFR OIS curve as the payment-lag-2 case but "
            "with payment_lag 0 on every helper. Each twin matches its own "
            "QuantLib reference at 1e-9, while the two curves differ from "
            "each other at the long end (measured: discount factors ~1.8e-7 "
            "apart at 30Y and ~1.8e-6 at 40Y, zero rates ~1.5e-8 at 30Y "
            "and ~1.5e-7 at 40Y) — the reproduction of the long-end "
            "discount-factor drift seen when the payment lag is ignored."
        ),
        "request": "curves/curves_usd_ois_sofr_paylag0_df_zero_long_end.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["OIS bootstrap", "SOFR", "payment_lag 0",
                      "long-end divergence twin", "discount factors",
                      "zero rates continuous"],
    },
    {
        "id": "curves_usd_ois_sofr_lookback2_lockout2_df_zero",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD SOFR OIS curve with 2-day lookback and 2-day lockout",
        "description": (
            "The SOFR OIS curve bootstrapped with lookback_days 2 and "
            "lockout_days 2 on every helper — the observation conventions "
            "used by lagged-payment overnight markets. Both parameters "
            "genuinely reach QuantLib (the resulting discount factors sit "
            "~6e-5 away from the no-lookback curve at the long end, far "
            "above the 1e-9 comparison tolerance) and the curve matches a "
            "QuantLib reference built with the same parameters. Wire "
            "lookback_days 0 means no lookback (QuantLib Null), so the "
            "off-state is locked by every other OIS case."
        ),
        "request": "curves/curves_usd_ois_sofr_lookback2_lockout2_df_zero.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["OIS bootstrap", "SOFR", "lookback_days 2",
                      "lockout_days 2", "discount factors",
                      "zero rates continuous"],
    },
    {
        "id": "curves_eur_depo_future_df_zero_tenor_grid",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR deposit+futures curve: discount factors and zero rates",
        "description": (
            "A EUR curve bootstrapped from a 3M deposit and a single "
            "money-market futures contract (IMM start 2025-03-19, 3 months, "
            "price 96.50 -> ~3.5%) sampled for discount factors and "
            "continuous zero rates at five monthly tenors bracketing the "
            "futures maturity. Pins the FuturesRateHelper pillar to native "
            "QuantLib: the helper's quote is the futures PRICE and convexity "
            "is QuantLib's dedicated argument."
        ),
        "request": "curves/curves_eur_depo_future_df_zero_tenor_grid.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["deposit+futures bootstrap", "FuturesRateHelper pillar",
                      "futures price quote", "convexity argument",
                      "discount factors", "zero rates continuous"],
    },
    {
        "id": "curves_eur_depo_swap_df_daily_range_grid",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR curve discount factors on a dense daily grid",
        "description": (
            "Discount factors sampled every calendar day for six months "
            "(2025-01-15 to 2025-07-15, 182 points) off the baseline "
            "curve. Exercises the RangeGrid daily stepping path and dense "
            "sampling across the deposit-dominated short end, including "
            "the DF=1 point at the curve's reference date."
        ),
        "request": "curves/curves_eur_depo_swap_df_daily_range_grid.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["RangeGrid daily", "182 grid points",
                      "discount factors", "curve short end"],
    },
    {
        "id": "curves_eur_depo_swap_zero_business_days_range_grid",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR curve zero rates, business days only, one year",
        "description": (
            "Continuous zero rates sampled on every TARGET business day "
            "for a year (weekends and TARGET holidays such as Good "
            "Friday, Easter Monday, May 1 and Christmas filtered out — "
            "~256 points). The first grid date equals the curve reference "
            "date, exercising the server's clamp of at-or-before-reference "
            "zero-rate queries to reference+1."
        ),
        "request": "curves/curves_eur_depo_swap_zero_business_days_range_grid.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["RangeGrid business days only", "TARGET holiday filter",
                      "zero rates", "reference-date clamp"],
    },
    {
        "id": "curves_usd_zero_curve_linear_df_zero",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD explicit zero-rate curve (Linear), DF and zero rates",
        "description": (
            "A curve defined directly by six explicit continuously "
            "compounded zero-rate points (no bootstrap) with Linear "
            "interpolation on the US government bond calendar, sampled for "
            "discount factors and zero rates at seven tenors. Exercises "
            "the ZeroRatePoint curve branch and a non-TARGET grid "
            "calendar."
        ),
        "request": "curves/curves_usd_zero_curve_linear_df_zero.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["explicit zero-rate curve", "Linear interpolation",
                      "US government bond calendar", "discount factors",
                      "zero rates"],
    },
    {
        "id": "curves_eur_depo_swap_all_measures_tenor_grid",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR curve, all three measures in one query",
        "description": (
            "One query returning three aligned series — discount factors, "
            "continuous zero rates and simple 6M period forwards — at nine "
            "tenors off the baseline curve. Exercises multi-measure series "
            "alignment in a single response."
        ),
        "request": "curves/curves_eur_depo_swap_all_measures_tenor_grid.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["DF + zero + forward in one query",
                      "multi-series alignment", "Period 6M forwards"],
    },
    {
        "id": "curves_usd_discount_curve_loglinear_df_zero",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD explicit discount-factor curve (LogLinear), DF and zero rates",
        "description": (
            "A curve defined directly by six explicit discount factors (no "
            "bootstrap) with LogLinear interpolation of the discount factors, "
            "sampled for discount factors and continuous zero rates at seven "
            "tenors. Exercises the DiscountFactorPoint curve branch feeding a "
            "QuantLib InterpolatedDiscountCurve<LogLinear> (native "
            "ql.DiscountCurve reference), the new bootstrap_trait "
            "InterpolatedDiscount, and the DF=1.0 reference-date anchor."
        ),
        "request": "curves/curves_usd_discount_curve_loglinear_df_zero.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["explicit discount-factor curve", "LogLinear DF interpolation",
                      "InterpolatedDiscount trait", "discount factors",
                      "zero rates"],
    },
    {
        "id": "curves_chf_negative_rate_discount_curve_loglinear_df_zero",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "CHF negative-rate explicit discount-factor curve (LogLinear), DF and zero rates",
        "description": (
            "An illustrative negative-rate curve defined directly by ten "
            "explicit discount factors (no bootstrap): zero rates of about "
            "-0.75% at the short end rising to +0.35% at 20Y, so seven of "
            "the nine pillars carry a discount factor above 1 (LogLinear "
            "interpolation of the discount factors). Sampled for discount "
            "factors and continuous zero rates at twelve tenors, seven on "
            "pillars and five between them (TARGET calendar). Exercises "
            "DiscountFactorPoint values above 1 feeding a QuantLib "
            "InterpolatedDiscountCurve<LogLinear> (native ql.DiscountCurve "
            "reference), negative zero rates out, and the DF=1.0 "
            "reference-date anchor."
        ),
        "request": "curves/curves_chf_negative_rate_discount_curve_loglinear_df_zero.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["explicit discount-factor curve", "LogLinear DF interpolation",
                      "InterpolatedDiscount trait", "discount factors above 1",
                      "negative rates", "discount factors", "zero rates"],
    },
    {
        "id": "curves_usd_discount_curve_linear_df_zero",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD explicit discount-factor curve (Linear), DF and zero rates",
        "description": (
            "The same five nodes as the Linear zero-rate distinctness curve, "
            "expressed here as explicit discount factors (DF_i = exp(-z_i t_i)) "
            "and interpolated LINEARLY in the discount factor "
            "(InterpolatedDiscount). Sampled at seven tenors, three of which "
            "(1Y, 2Y, 7Y) land on nodes and four (6M, 18M, 3Y, 5Y) fall "
            "between them. At the nodes this curve agrees with the Linear "
            "zero-rate curve to machine precision (same DFs), but OFF the "
            "nodes the two differ because linear-in-DF is not the same curve "
            "as linear-in-zero-rate — the whole point of interpolating "
            "discount factors directly. QuantLib-python exposes no "
            "Linear-interpolated discount-curve class, so the reference "
            "replicates InterpolatedDiscountCurve<Linear> exactly on QuantLib "
            "primitives."
        ),
        "request": "curves/curves_usd_discount_curve_linear_df_zero.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["explicit discount-factor curve", "Linear DF interpolation",
                      "InterpolatedDiscount trait", "distinct from zero interp",
                      "discount factors", "zero rates"],
    },
    {
        "id": "curves_usd_zero_curve_linear_distinct",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD explicit zero-rate curve (Linear) — distinctness partner",
        "description": (
            "The zero-rate twin of the Linear discount-factor curve: the same "
            "five nodes and grid, but the market data is given as continuously "
            "compounded zero rates and interpolated LINEARLY in the zero rate "
            "(InterpolatedZero). Its node discount factors equal the "
            "discount-factor curve's inputs (DF_i = exp(-z_i t_i)), so the two "
            "curves coincide at the nodes but diverge between them. Pair this "
            "with curves_usd_discount_curve_linear_df_zero to see that "
            "interpolating discount factors gives a genuinely different curve "
            "than interpolating zero rates for identical market data."
        ),
        "request": "curves/curves_usd_zero_curve_linear_distinct.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["explicit zero-rate curve", "Linear zero interpolation",
                      "InterpolatedZero trait", "distinctness partner",
                      "discount factors", "zero rates"],
    },
    {
        "id": "curves_usd_forward_curve_linear_fwd_zero",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD explicit forward-rate curve (Linear), DF, zero and forward",
        "description": (
            "A curve defined directly by six explicit instantaneous, "
            "continuously-compounded forward rates (no bootstrap) with LINEAR "
            "interpolation of the forward rate (InterpolatedFwd). Sampled for "
            "discount factors, continuous zero rates and instantaneous forwards "
            "at seven tenors. Exercises the new ForwardRatePoint curve branch "
            "feeding a QuantLib InterpolatedForwardCurve<Linear> (native "
            "ql.LinearForwardCurve reference): the server interpolates the "
            "forward rate directly and integrates it to obtain zero rates and "
            "discount factors, a genuinely different quantity than "
            "interpolating zero rates or discount factors."
        ),
        "request": "curves/curves_usd_forward_curve_linear_fwd_zero.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["explicit forward-rate curve", "Linear forward interpolation",
                      "InterpolatedFwd trait", "instantaneous forward",
                      "discount factors", "zero rates"],
    },
    {
        "id": "curves_usd_forward_curve_backwardflat_fwd_zero",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD explicit forward-rate curve (BackwardFlat), DF and zero rates",
        "description": (
            "The same six forward-rate nodes as the Linear forward curve, but "
            "interpolated BACKWARD-FLAT in the forward rate (InterpolatedFwd). "
            "Sampled for discount factors and continuous zero rates at seven "
            "tenors. Exercises InterpolatedForwardCurve<BackwardFlat> (native "
            "ql.ForwardCurve reference, the QuantLib BackwardFlat typedef) so "
            "the forward family is covered by a second interpolator whose "
            "piecewise-constant forwards give distinctly different off-node "
            "zero rates than the Linear curve."
        ),
        "request": "curves/curves_usd_forward_curve_backwardflat_fwd_zero.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["explicit forward-rate curve", "BackwardFlat forward interpolation",
                      "InterpolatedFwd trait", "discount factors", "zero rates"],
    },
    {
        "id": "curves_usd_zero_curve_fwd_numbers_distinct",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "USD explicit zero-rate curve (Linear) — forward distinctness partner",
        "description": (
            "The distinctness partner for the Linear forward curve: the SAME "
            "six node dates and numeric values and the SAME Linear "
            "interpolation and grid, but the numbers are interpreted as "
            "continuously-compounded ZERO rates (InterpolatedZero) instead of "
            "instantaneous forward rates. Because a forward curve's node "
            "discount factor is a path integral of the interpolated forwards "
            "while a zero curve's is exp(-z*t), the two curves differ even AT "
            "the nodes (they are not per-node equivalent), and they diverge "
            "further off-node. Pair this with "
            "curves_usd_forward_curve_linear_fwd_zero to see that interpolating "
            "the forward rate yields a genuinely different curve than "
            "interpolating the zero rate for identical node numbers; each "
            "matches its own QuantLib reference."
        ),
        "request": "curves/curves_usd_zero_curve_fwd_numbers_distinct.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["explicit zero-rate curve", "Linear zero interpolation",
                      "InterpolatedZero trait", "forward distinctness partner",
                      "discount factors", "zero rates"],
    },

    # ------------------------------------------------------------------
    # Calendars — date-utility endpoints (compare="exact": the returned
    # date list / advanced date must equal the QuantLib reference verbatim,
    # no tolerance; each case pins the CalendarToQL enum mapping too)
    # ------------------------------------------------------------------
    {
        "id": "cal_bd_target_easter_2025",
        "product": "calendar_business_days",
        "family": "Calendars",
        "title": "TARGET business days across Easter 2025",
        "description": (
            "The business dates from 2025-04-14 to 2025-04-25 on the TARGET "
            "calendar, a two-week window containing Good Friday (Apr 18) "
            "and Easter Monday (Apr 21) plus a weekend — 8 of the 12 days "
            "survive. Both endpoints included (the defaults)."
        ),
        "request": "calendar/cal_bd_target_easter_2025.json",
        "list_key": "dates",
        "ql_pricer": "calendar_business_days_ql",
        "compare": "exact",
        "exercises": ["business days", "TARGET", "Good Friday",
                      "Easter Monday", "inclusive endpoints"],
    },
    {
        "id": "cal_bd_usgovbond_july4_2025",
        "product": "calendar_business_days",
        "family": "Calendars",
        "title": "US government bond business days around July 4, 2025",
        "description": (
            "The business dates from 2025-06-30 to 2025-07-11 on the US "
            "government bond (SIFMA) calendar: Independence Day falls on a "
            "Friday, so the two-week window keeps 9 of its 10 weekdays. "
            "Pins the UnitedStatesGovernmentBond enum mapping on a "
            "date-utility endpoint."
        ),
        "request": "calendar/cal_bd_usgovbond_july4_2025.json",
        "list_key": "dates",
        "ql_pricer": "calendar_business_days_ql",
        "compare": "exact",
        "exercises": ["business days", "US government bond calendar",
                      "Independence Day", "single-holiday week"],
    },
    {
        "id": "cal_bd_uk_year_end_exclusive_ends",
        "product": "calendar_business_days",
        "family": "Calendars",
        "title": "UK year-end business days, both endpoints excluded",
        "description": (
            "The business dates strictly between 2025-12-24 and 2026-01-02 "
            "on the UnitedKingdom calendar (include_start and include_end "
            "both false). Christmas, Boxing Day and New Year's Day drop "
            "out, and because both excluded endpoints are themselves "
            "business days, only Dec 29-31 remain — pinning the endpoint "
            "flags and a year boundary in one case."
        ),
        "request": "calendar/cal_bd_uk_year_end_exclusive_ends.json",
        "list_key": "dates",
        "ql_pricer": "calendar_business_days_ql",
        "compare": "exact",
        "exercises": ["business days", "UnitedKingdom calendar",
                      "exclusive endpoints", "year boundary",
                      "Christmas/Boxing Day/New Year"],
    },
    {
        "id": "cal_bd_japan_golden_week_2025",
        "product": "calendar_business_days",
        "family": "Calendars",
        "title": "Japan business days through Golden Week 2025",
        "description": (
            "The business dates from 2025-04-28 to 2025-05-09 on the Japan "
            "calendar: Showa Day (Apr 29), Constitution/Greenery/Children's "
            "Day (May 3-5) and the May 6 substitute holiday all drop out. "
            "Exercises a calendar with substitute-holiday rules that no "
            "pricing case in the catalog touches."
        ),
        "request": "calendar/cal_bd_japan_golden_week_2025.json",
        "list_key": "dates",
        "ql_pricer": "calendar_business_days_ql",
        "compare": "exact",
        "exercises": ["business days", "Japan calendar", "Golden Week",
                      "substitute holiday"],
    },
    {
        "id": "cal_hol_target_2025",
        "product": "calendar_holidays",
        "family": "Calendars",
        "title": "TARGET holidays for calendar year 2025",
        "description": (
            "The holiday list for the whole of 2025 on the TARGET calendar "
            "with weekends excluded (the default): New Year's Day, Good "
            "Friday, Easter Monday, Labour Day, Christmas and St. "
            "Stephen's Day — six dates. The baseline holidays query."
        ),
        "request": "calendar/cal_hol_target_2025.json",
        "list_key": "dates",
        "ql_pricer": "calendar_holidays_ql",
        "compare": "exact",
        "exercises": ["holidays", "TARGET", "full calendar year",
                      "weekends excluded"],
    },
    {
        "id": "cal_hol_usnyse_2025_h1",
        "product": "calendar_holidays",
        "family": "Calendars",
        "title": "NYSE holidays, first half of 2025",
        "description": (
            "The New York Stock Exchange holiday list from 2025-01-01 to "
            "2025-06-30: New Year, the January 9 national day of mourning, "
            "Martin Luther King Day, Washington's Birthday, Good Friday, "
            "Memorial Day and Juneteenth — seven weekday closures. Pins "
            "the UnitedStatesNYSE enum mapping (a different holiday set "
            "than the SIFMA government bond calendar)."
        ),
        "request": "calendar/cal_hol_usnyse_2025_h1.json",
        "list_key": "dates",
        "ql_pricer": "calendar_holidays_ql",
        "compare": "exact",
        "exercises": ["holidays", "NYSE calendar", "exchange closures",
                      "US market variant mapping"],
    },
    {
        "id": "cal_hol_uk_festive_include_weekends",
        "product": "calendar_holidays",
        "family": "Calendars",
        "title": "UK festive-season non-business days, weekends included",
        "description": (
            "Every non-business day from 2025-12-20 to 2026-01-05 on the "
            "UnitedKingdom calendar with include_weekends=true: the "
            "December and January weekends interleaved with Christmas, "
            "Boxing Day and New Year's Day — nine dates across a year "
            "boundary. Exercises the include_weekends flag."
        ),
        "request": "calendar/cal_hol_uk_festive_include_weekends.json",
        "list_key": "dates",
        "ql_pricer": "calendar_holidays_ql",
        "compare": "exact",
        "exercises": ["holidays", "UnitedKingdom calendar",
                      "include_weekends", "year boundary"],
    },
    {
        "id": "cal_adv_target_10bd_over_easter",
        "product": "calendar_advance",
        "family": "Calendars",
        "title": "TARGET: advance 10 business days across Easter",
        "description": (
            "2025-04-14 advanced by 10 business days on TARGET: the count "
            "skips two weekends plus Good Friday and Easter Monday, "
            "landing on 2025-04-30. Business-day stepping is "
            "convention-independent, so this pins the Days unit and the "
            "holiday skips themselves."
        ),
        "request": "calendar/cal_adv_target_10bd_over_easter.json",
        "list_key": "advanced_date",
        "ql_pricer": "calendar_advance_ql",
        "compare": "exact",
        "exercises": ["advance", "10 business days", "TARGET",
                      "Easter holidays skipped"],
    },
    {
        "id": "cal_adv_target_1m_following_crosses_month",
        "product": "calendar_advance",
        "family": "Calendars",
        "title": "TARGET: +1 month, Following rolls into September",
        "description": (
            "2025-07-31 plus one month lands on Sunday 2025-08-31; under "
            "the Following convention the result rolls forward out of the "
            "month to Monday 2025-09-01. Paired with the ModifiedFollowing "
            "case on the identical input, this pins the convention "
            "difference at a month end."
        ),
        "request": "calendar/cal_adv_target_1m_following_crosses_month.json",
        "list_key": "advanced_date",
        "ql_pricer": "calendar_advance_ql",
        "compare": "exact",
        "exercises": ["advance", "1 month", "Following",
                      "weekend landing", "rolls past month end"],
    },
    {
        "id": "cal_adv_target_1m_modfollowing_rolls_back",
        "product": "calendar_advance",
        "family": "Calendars",
        "title": "TARGET: +1 month, ModifiedFollowing stays in August",
        "description": (
            "The same 2025-07-31 plus one month onto Sunday 2025-08-31, "
            "but under ModifiedFollowing: rolling forward would leave "
            "August, so the date rolls back to Friday 2025-08-29 instead. "
            "The counterpart of the Following case — same input, different "
            "convention, different month."
        ),
        "request": "calendar/cal_adv_target_1m_modfollowing_rolls_back.json",
        "list_key": "advanced_date",
        "ql_pricer": "calendar_advance_ql",
        "compare": "exact",
        "exercises": ["advance", "1 month", "ModifiedFollowing",
                      "weekend landing", "rolls back within month"],
    },
    {
        "id": "cal_adv_target_eom_jan31_1m",
        "product": "calendar_advance",
        "family": "Calendars",
        "title": "TARGET: +1 month from Jan 31 with end-of-month rule",
        "description": (
            "2025-01-31 (the last business day of January) plus one month "
            "with end_of_month=true: the end-of-month rule maps it to the "
            "last business day of February, 2025-02-28, rather than a "
            "plain day-of-month shift. Exercises the end_of_month flag on "
            "the wire."
        ),
        "request": "calendar/cal_adv_target_eom_jan31_1m.json",
        "list_key": "advanced_date",
        "ql_pricer": "calendar_advance_ql",
        "compare": "exact",
        "exercises": ["advance", "1 month", "end-of-month rule",
                      "month-end roll", "TARGET"],
    },
    {
        "id": "cal_adv_usgovbond_2w_preceding_july4",
        "product": "calendar_advance",
        "family": "Calendars",
        "title": "US government bond: +2 weeks, Preceding off July 4",
        "description": (
            "2025-06-20 plus two weeks lands exactly on Independence Day "
            "(Friday 2025-07-04); under the Preceding convention the "
            "result rolls back to Thursday 2025-07-03. A holiday (not "
            "weekend) landing that forces an adjustment, on the Weeks "
            "unit and the SIFMA calendar."
        ),
        "request": "calendar/cal_adv_usgovbond_2w_preceding_july4.json",
        "list_key": "advanced_date",
        "ql_pricer": "calendar_advance_ql",
        "compare": "exact",
        "exercises": ["advance", "2 weeks", "Preceding",
                      "holiday landing", "US government bond calendar"],
    },
    {
        "id": "cal_adv_uk_1y_weekend_following",
        "product": "calendar_advance",
        "family": "Calendars",
        "title": "UK: +1 year onto a Saturday, Following",
        "description": (
            "2025-08-22 plus one year on the UnitedKingdom calendar lands "
            "on Saturday 2026-08-22 and rolls Following to Monday "
            "2026-08-24 (the August bank holiday is the following Monday, "
            "Aug 31, so the 24th stands). Exercises the Years unit and a "
            "weekend adjustment on a non-TARGET calendar."
        ),
        "request": "calendar/cal_adv_uk_1y_weekend_following.json",
        "list_key": "advanced_date",
        "ql_pricer": "calendar_advance_ql",
        "compare": "exact",
        "exercises": ["advance", "1 year", "Following", "weekend landing",
                      "UnitedKingdom calendar"],
    },
    # ------------------------------------------------------------------
    # Inflation — zero-coupon (ZCIIS) and year-on-year (YYIIS) inflation
    # swaps priced on bootstrapped zero/YoY inflation curves. Note the
    # QuantLib direction conventions both sides implement: a ZCIIS "Payer"
    # pays the inflation leg and receives fixed, while a YYIIS "Payer" pays
    # the fixed leg and receives the YoY leg.
    # ------------------------------------------------------------------
    {
        "id": "zciis_eur_5y_payer_linear_obs",
        "product": "zero_coupon_inflation_swap",
        "family": "Inflation",
        "title": "EUR 5Y ZCIIS, pay inflation vs 2.10% fixed, Linear CPI",
        "description": (
            "Baseline zero-coupon inflation swap: pay realized HICP "
            "inflation compounded over 5 years, receive 2.10% fixed "
            "compounded, on 1m notional (TARGET, Act/365F, 3M observation "
            "lag, linearly interpolated monthly CPI observations). The zero "
            "inflation curve is bootstrapped from ZCIIS quotes (1Y 2.00% to "
            "10Y 2.35%) on the EUR deposit+swap nominal curve; the 5Y "
            "breakeven of ~2.20% sits above the 2.10% fixed leg, so the "
            "payer of inflation is underwater."
        ),
        "request": "inflation/zciis_eur_5y_payer_linear_obs.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["ZCIIS", "pay inflation", "CPI Linear observation",
                      "3M observation lag", "zero-inflation bootstrap"],
    },
    {
        "id": "zciis_eur_5y_receiver_linear_obs",
        "product": "zero_coupon_inflation_swap",
        "family": "Inflation",
        "title": "EUR 5Y ZCIIS, same trade receiving inflation",
        "description": (
            "The other side of the baseline trade: receive realized HICP "
            "inflation, pay 2.10% fixed, on identical market data. "
            "Everything else is unchanged, so the NPV is the exact negative "
            "of the payer case, pinning the ZCIIS direction convention end "
            "to end."
        ),
        "request": "inflation/zciis_eur_5y_receiver_linear_obs.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["ZCIIS", "receive inflation", "sign flip",
                      "CPI Linear observation"],
    },
    {
        "id": "zciis_eur_10y_payer_linear_obs",
        "product": "zero_coupon_inflation_swap",
        "family": "Inflation",
        "title": "EUR 10Y ZCIIS, pay inflation vs 2.40% fixed",
        "description": (
            "Long-dated zero-coupon inflation swap out to the curve's 10Y "
            "2.35% pillar: pay 10 years of compounded HICP inflation, "
            "receive 2.40% fixed compounded. The fixed leg sits above the "
            "10Y breakeven, so the payer of inflation is ahead. Exercises "
            "the long end of the zero-inflation bootstrap and a decade of "
            "compounding on both legs."
        ),
        "request": "inflation/zciis_eur_10y_payer_linear_obs.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["ZCIIS", "pay inflation", "10Y maturity",
                      "curve long end", "positive NPV"],
    },
    {
        "id": "zciis_eur_3y_payer_asindex_obs",
        "product": "zero_coupon_inflation_swap",
        "family": "Inflation",
        "title": "EUR 3Y ZCIIS, AsIndex (flat monthly) CPI observation",
        "description": (
            "A 3Y zero-coupon inflation swap whose CPI observations use "
            "AsIndex interpolation on both the trade and the curve helpers: "
            "the index is built non-interpolated, so each observation reads "
            "the fixing of the observation month as-is instead of "
            "interpolating within the month. Pays inflation vs 2.05% fixed "
            "against a ~2.10% 3Y breakeven."
        ),
        "request": "inflation/zciis_eur_3y_payer_asindex_obs.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["ZCIIS", "CPI AsIndex observation",
                      "flat monthly fixing", "3Y maturity"],
    },
    {
        "id": "zciis_eur_5y_payer_6m_observation_lag",
        "product": "zero_coupon_inflation_swap",
        "family": "Inflation",
        "title": "EUR 5Y ZCIIS with a 6M observation lag",
        "description": (
            "The baseline 5Y trade with the trade-level observation lag "
            "widened from 3 to 6 months (the curve helpers keep their 3M "
            "lag), so both the base CPI (July/August 2024 fixings) and the "
            "final observation shift back a quarter and the breakeven drops "
            "to ~2.17%. Exercises the trade observation lag independently "
            "of the curve's."
        ),
        "request": "inflation/zciis_eur_5y_payer_6m_observation_lag.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["ZCIIS", "6M observation lag",
                      "trade lag != helper lag", "past CPI fixings"],
    },
    {
        "id": "zciis_eur_5y_payer_dated_helpers",
        "product": "zero_coupon_inflation_swap",
        "family": "Inflation",
        "title": "EUR 5Y ZCIIS on a curve with explicit-date helpers",
        "description": (
            "The baseline 5Y trade priced on a zero-inflation curve whose "
            "helpers carry explicit end dates (July anniversaries, "
            "2026-07-15 to 2035-07-15, one landing on a Saturday and used "
            "verbatim) instead of tenors, so every pillar sits half a year "
            "off the trade's dates and the 5Y observation is a genuine "
            "interpolation between the 2030 and 2032 pillars. Exercises "
            "the end_date branch of the helper date resolution."
        ),
        "request": "inflation/zciis_eur_5y_payer_dated_helpers.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["ZCIIS", "explicit end-date helpers",
                      "off-grid pillars", "weekend helper maturity"],
    },
    {
        "id": "yyiis_eur_5y_receiver_annual",
        "product": "year_on_year_inflation_swap",
        "family": "Inflation",
        "title": "EUR 5Y YoY inflation swap, receive 2.15% fixed",
        "description": (
            "Baseline year-on-year inflation swap: receive 2.15% fixed "
            "annually (Act/365F), pay the annual year-on-year HICP rate, "
            "on 1m notional (TARGET, Modified Following, 3M observation "
            "lag, Linear interpolation). The YoY curve is bootstrapped "
            "from YoY swap quotes (1Y 2.00% to 7Y 2.25%) whose helpers "
            "discount on the nominal curve; the 5Y fair rate of ~2.20% "
            "sits above the fixed leg, so the fixed receiver is behind."
        ),
        "request": "inflation/yyiis_eur_5y_receiver_annual.json",
        "list_key": "swaps",
        "ql_pricer": "price_year_on_year_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YYIIS", "receive fixed", "annual YoY coupons",
                      "YoY-inflation bootstrap", "3M observation lag"],
    },
    {
        "id": "yyiis_eur_5y_payer_annual",
        "product": "year_on_year_inflation_swap",
        "family": "Inflation",
        "title": "EUR 5Y YoY inflation swap, same trade paying fixed",
        "description": (
            "The other side of the baseline YoY trade: pay 2.15% fixed, "
            "receive the annual year-on-year HICP rate, on identical "
            "market data. The NPV is the exact negative of the receiver "
            "case, pinning the YYIIS direction convention (a QuantLib "
            "YoY-swap Payer pays the fixed leg) end to end."
        ),
        "request": "inflation/yyiis_eur_5y_payer_annual.json",
        "list_key": "swaps",
        "ql_pricer": "price_year_on_year_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YYIIS", "pay fixed", "sign flip",
                      "annual YoY coupons"],
    },
    {
        "id": "yyiis_eur_3y_receiver_semiannual_30360",
        "product": "year_on_year_inflation_swap",
        "family": "Inflation",
        "title": "EUR 3Y YoY swap, semiannual, 30/360 fixed vs Act/360 YoY",
        "description": (
            "A 3Y year-on-year swap with semiannual schedules on both legs "
            "and split day counts: the 2.10% fixed leg accrues 30/360 while "
            "the YoY leg accrues Act/360, so each semiannual YoY coupon "
            "observes the year-on-year rate at its own lagged date on the "
            "annually-quoted curve. Exercises non-annual YoY periods and "
            "per-leg day-count overrides."
        ),
        "request": "inflation/yyiis_eur_3y_receiver_semiannual_30360.json",
        "list_key": "swaps",
        "ql_pricer": "price_year_on_year_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YYIIS", "semiannual schedules", "fixed 30/360",
                      "YoY Act/360", "day-count split"],
    },
    {
        "id": "yyiis_eur_5y_payer_spread25bp",
        "product": "year_on_year_inflation_swap",
        "family": "Inflation",
        "title": "EUR 5Y YoY swap, +25bp spread on the YoY leg",
        "description": (
            "The 5Y YoY trade paying 2.20% fixed against the year-on-year "
            "HICP rate plus a 25bp spread, so the effective fair fixed "
            "rate rises to ~2.45% and the fixed payer is well ahead. "
            "Exercises the YoY-leg spread field end to end."
        ),
        "request": "inflation/yyiis_eur_5y_payer_spread25bp.json",
        "list_key": "swaps",
        "ql_pricer": "price_year_on_year_inflation_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YYIIS", "pay fixed", "YoY spread +25bp",
                      "positive NPV"],
    },

    # ------------------------------------------------------------------
    # Inflation — year-on-year inflation caps / floors / collars
    # (QuantLib YoYInflationCapFloor over the same YoY index/curve the YYIIS
    # path uses; forward YoY rates on this curve run 2.01% (1Y) to 2.42% (5Y)).
    # ------------------------------------------------------------------
    {
        "id": "yoy_cf_eur_5y_cap_150bp_black_bites",
        "product": "year_on_year_inflation_cap_floor",
        "family": "Inflation",
        "title": "EUR 5Y YoY inflation cap struck at 1.50%, Black engine",
        "description": (
            "A 5Y year-on-year inflation cap struck at 1.50%, well below the "
            "2.01%-2.42% forward YoY rates on the curve, so every optionlet is "
            "in the money and the cap bites: NPV ~= 31,885 on 1m notional at "
            "1% lognormal vol (Black engine). Contrast the 2.80% out-of-the-"
            "money cap below (~0.11)."
        ),
        "request": "inflation_cap_floor/yoy_cf_eur_5y_cap_150bp_black_bites.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_year_on_year_inflation_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YoY inflation cap", "in-the-money / bites", "Black engine",
                      "constant YoY optionlet vol"],
    },
    {
        "id": "yoy_cf_eur_5y_cap_280bp_black_otm",
        "product": "year_on_year_inflation_cap_floor",
        "family": "Inflation",
        "title": "EUR 5Y YoY inflation cap struck at 2.80%, out of the money",
        "description": (
            "The same 5Y YoY cap struck at 2.80%, above every forward YoY rate "
            "(2.01%-2.42%), so it holds only time value: NPV ~= 0.11 on 1m "
            "notional at 2% lognormal vol (Black engine). Pins the "
            "out-of-the-money tail against the biting 1.50% cap."
        ),
        "request": "inflation_cap_floor/yoy_cf_eur_5y_cap_280bp_black_otm.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_year_on_year_inflation_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YoY inflation cap", "out of the money", "small NPV",
                      "Black engine"],
    },
    {
        "id": "yoy_cf_eur_5y_floor_300bp_black_bites",
        "product": "year_on_year_inflation_cap_floor",
        "family": "Inflation",
        "title": "EUR 5Y YoY inflation floor struck at 3.00%, Black engine",
        "description": (
            "A 5Y year-on-year inflation floor struck at 3.00%, above every "
            "forward YoY rate (2.01%-2.42%), so every optionlet is in the money "
            "and the floor bites: NPV ~= 36,683 on 1m notional at 1% lognormal "
            "vol (Black engine)."
        ),
        "request": "inflation_cap_floor/yoy_cf_eur_5y_floor_300bp_black_bites.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_year_on_year_inflation_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YoY inflation floor", "in-the-money / bites",
                      "Black engine"],
    },
    {
        "id": "yoy_cf_eur_5y_collar_black",
        "product": "year_on_year_inflation_cap_floor",
        "family": "Inflation",
        "title": "EUR 5Y YoY inflation collar (long 2.50% cap, short 1.50% floor)",
        "description": (
            "A 5Y year-on-year inflation collar: long the 2.50% cap, short the "
            "1.50% floor. The cap sits just above most forward YoY rates and "
            "the floor well below them, so the two legs nearly offset: NPV ~= "
            "10.90 on 1m notional at 1% lognormal vol (Black engine). Exercises "
            "the Collar type (both strikes required, cap_rate >= floor_rate)."
        ),
        "request": "inflation_cap_floor/yoy_cf_eur_5y_collar_black.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_year_on_year_inflation_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YoY inflation collar", "long cap short floor",
                      "cap >= floor", "Black engine"],
    },
    {
        "id": "yoy_cf_eur_5y_cap_150bp_bachelier",
        "product": "year_on_year_inflation_cap_floor",
        "family": "Inflation",
        "title": "EUR 5Y YoY inflation cap struck at 1.50%, Bachelier engine",
        "description": (
            "The biting 5Y 1.50% YoY cap repriced with the Bachelier (normal-"
            "vol) engine at 0.50% normal vol: NPV ~= 36,138 on 1m notional. "
            "Exercises the normal-vol pricing formula against the same "
            "in-the-money strip the Black case covers."
        ),
        "request": "inflation_cap_floor/yoy_cf_eur_5y_cap_150bp_bachelier.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_year_on_year_inflation_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YoY inflation cap", "Bachelier / normal vol",
                      "in-the-money"],
    },
    {
        "id": "yoy_cf_eur_3y_cap_175bp_udblack",
        "product": "year_on_year_inflation_cap_floor",
        "family": "Inflation",
        "title": "EUR 3Y YoY inflation cap struck at 1.75%, unit-displaced Black",
        "description": (
            "A shorter 3Y year-on-year inflation cap struck at 1.75% priced "
            "with the unit-displaced Black engine at 1% vol: NPV ~= 21,247 on "
            "1m notional. Exercises a second strike and maturity and the third "
            "(unit-displaced Black) engine variant."
        ),
        "request": "inflation_cap_floor/yoy_cf_eur_3y_cap_175bp_udblack.json",
        "list_key": "cap_floors",
        "ql_pricer": "price_year_on_year_inflation_cap_floor_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["YoY inflation cap", "unit-displaced Black",
                      "3Y maturity", "second strike"],
    },

    # ------------------------------------------------------------------
    # Equity — European vanilla options (Black-Scholes-Merton)
    # ------------------------------------------------------------------
    {
        "id": "eqopt_eur_call_atm_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European call, at the money",
        "description": (
            "Baseline equity option: a European call on a 100.00 spot "
            "struck at 100.00, expiring in one year, 20% flat Black vol, "
            "3% continuous risk-free zero curve, zero dividend yield. "
            "Priced with the analytic Black-Scholes-Merton (European) "
            "engine on both sides."
        ),
        "request": "equity/eqopt_eur_call_atm_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "call", "at-the-money strike",
                      "analytic BSM engine", "flat 20% vol",
                      "zero dividend yield"],
    },
    {
        "id": "eqopt_eur_call_on_ssvi_slices",
        "product": "equity_option",
        "family": "Equity",
        "title": "European call on eSSVI slices, between two slices",
        "description": (
            "A European call (strike 6100, expiry 2027-07-21, between the "
            "six-month and one-year slices) on an SsviVolSpec payload of five "
            "SPX-like eSSVI slices with their forwards (spot 6000): the "
            "analytic Black-Scholes engine reads the eSSVI total variance at "
            "(T, K), theta, psi and rho psi interpolated linearly in time, the "
            "moneyness taken against the reference forward through the slice "
            "forwards. The reference rebuilds the surface in Python."
        ),
        "request": "equity/eqopt_eur_call_on_ssvi_slices.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "call", "eSSVI slices", "SsviVolSpec",
                      "analytic BSM engine", "time interpolation"],
    },
    {
        "id": "eqopt_eur_put_atm_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European put, at the money",
        "description": (
            "The put twin of the baseline trade: same 100.00 spot, 100.00 "
            "strike, 1Y expiry, 20% vol and 3% risk-free curve. With zero "
            "dividends the call and put premiums differ by exactly the "
            "put-call parity gap, pinning the option-type flag end to end."
        ),
        "request": "equity/eqopt_eur_put_atm_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "put", "at-the-money strike",
                      "option-type flip", "analytic BSM engine"],
    },
    {
        "id": "eqopt_eur_call_itm_k80_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European call struck at 80, deep in the money",
        "description": (
            "The baseline 1Y call struck at 80.00 against the 100.00 spot, "
            "so exercise is close to certain and the premium is dominated "
            "by intrinsic value (spot minus discounted strike). Pins the "
            "high-premium end of the strike spectrum."
        ),
        "request": "equity/eqopt_eur_call_itm_k80_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "call", "in-the-money strike",
                      "intrinsic-dominated"],
    },
    {
        "id": "eqopt_eur_call_otm_k120_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European call struck at 120, out of the money",
        "description": (
            "The baseline 1Y call struck at 120.00, 20% above spot, so the "
            "premium is pure time value and small relative to spot — the "
            "tail where a vol or day-count slip is proportionally largest."
        ),
        "request": "equity/eqopt_eur_call_otm_k120_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "call", "out-of-the-money strike",
                      "time-value only"],
    },
    {
        "id": "eqopt_eur_put_itm_k120_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European put struck at 120, in the money",
        "description": (
            "1Y put struck at 120.00 against the 100.00 spot — the "
            "protective-put side of the moneyness spectrum, with the "
            "premium dominated by the intrinsic value of selling 20% above "
            "market."
        ),
        "request": "equity/eqopt_eur_put_itm_k120_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "put", "in-the-money strike",
                      "intrinsic-dominated"],
    },
    {
        "id": "eqopt_eur_put_otm_k80_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European put struck at 80, out of the money",
        "description": (
            "1Y put struck at 80.00, 20% below spot — cheap crash "
            "protection whose premium is pure time value. Together with "
            "the 120 put it brackets the put moneyness spectrum."
        ),
        "request": "equity/eqopt_eur_put_otm_k80_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "put", "out-of-the-money strike",
                      "time-value only"],
    },
    {
        "id": "eqopt_eur_call_atm_1y_div_yield_2_5pct",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European call with a 2.5% dividend yield",
        "description": (
            "The baseline at-the-money 1Y call on an underlying paying a "
            "2.5% continuous dividend yield: the underlying spec's "
            "dividend curve is a flat 2.5% zero curve feeding the "
            "Black-Scholes-Merton process, so the forward drops below "
            "spot and the call premium falls versus the zero-dividend "
            "baseline. Pins the dividend-yield leg of the process."
        ),
        "request": "equity/eqopt_eur_call_atm_1y_div_yield_2_5pct.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "call", "continuous dividend yield 2.5%",
                      "BSM dividend leg"],
    },
    {
        "id": "eqopt_eur_put_atm_2y_vol35",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 2Y European put, 35% vol",
        "description": (
            "Longer-dated, higher-vol variation: an at-the-money put "
            "expiring in two years on a flat 35% Black vol. Exercises a "
            "second vol level and a second expiry on the same market "
            "data skeleton."
        ),
        "request": "equity/eqopt_eur_put_atm_2y_vol35.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "put", "2Y expiry", "flat 35% vol",
                      "vol/expiry variation"],
    },
    {
        "id": "eqopt_eur_call_atm_3m_short_dated",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 3M European call, short-dated",
        "description": (
            "Short-dated variation: the at-the-money call expiring in "
            "three months (2025-04-15), where the premium is small and "
            "most sensitive to the day-count handling of the short "
            "time-to-expiry."
        ),
        "request": "equity/eqopt_eur_call_atm_3m_short_dated.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "call", "3M expiry", "short-dated",
                      "small premium"],
    },
    {
        "id": "eqopt_eur_call_atm_1y_qty100",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European call, 100 options",
        "description": (
            "The baseline at-the-money 1Y call with quantity 100: the "
            "response NPV is the per-option premium scaled by the trade's "
            "quantity on both sides, pinning the quantity field end to "
            "end (exactly 100x the single-option baseline)."
        ),
        "request": "equity/eqopt_eur_call_atm_1y_qty100.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "call", "quantity 100",
                      "quantity scaling"],
    },
    {
        "id": "eqopt_eur_call_atm_1y_discrete_div",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European call with two discrete cash dividends",
        "description": (
            "The baseline at-the-money 1Y call on an underlying paying two "
            "2.50 discrete cash dividends (ex-dates 2025-04-15 and "
            "2025-10-15) before expiry. The underlying spec's "
            "discrete_dividends are turned into a FixedDividend schedule and "
            "priced with the escrowed-dividend analytic European engine "
            "(AnalyticDividendEuropeanEngine) on both sides, layered on top "
            "of the continuous dividend-yield curve. The escrowed cash lowers "
            "the effective forward, so the call premium drops well below the "
            "zero-dividend baseline. Pins the discrete-dividend path end to "
            "end."
        ),
        "request": "equity/eqopt_eur_call_atm_1y_discrete_div.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "call", "discrete cash dividends",
                      "escrowed-dividend analytic engine"],
    },
    {
        "id": "eqopt_amer_call_atm_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y American call, at the money",
        "description": (
            "An at-the-money American call struck at 100.00 on the 100.00 "
            "spot, exercisable any time up to the 2026-01-15 expiry. Priced "
            "with QuantLib's finite-difference Black-Scholes engine on both "
            "sides. With a zero dividend yield early exercise is never "
            "optimal, so the premium coincides with the European call — "
            "pinning the American exercise path against a known value."
        ),
        "request": "equity/eqopt_amer_call_atm_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["American", "call", "finite-difference BS engine",
                      "at-the-money strike"],
    },
    {
        "id": "eqopt_amer_put_atm_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y American put, at the money",
        "description": (
            "The American put twin: at-the-money strike 100.00, 1Y expiry, "
            "20% vol, 3% risk-free curve. Unlike the call, the American put "
            "carries a genuine early-exercise premium over its European "
            "counterpart, exercising the finite-difference free-boundary "
            "solve on both sides."
        ),
        "request": "equity/eqopt_amer_put_atm_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["American", "put", "early-exercise premium",
                      "finite-difference BS engine"],
    },
    {
        "id": "eqopt_berm_call_atm_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y Bermudan call, three exercise dates",
        "description": (
            "An at-the-money Bermudan call exercisable on three dates "
            "(2025-07-15, 2025-10-15 and the 2026-01-15 expiry). Priced with "
            "the finite-difference Black-Scholes engine driven by an explicit "
            "BermudanExercise on both sides, pinning the multi-date exercise "
            "schedule end to end."
        ),
        "request": "equity/eqopt_berm_call_atm_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["Bermudan", "call", "three exercise dates",
                      "finite-difference BS engine"],
    },
    {
        "id": "eqopt_eur_cash_or_nothing_call_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European cash-or-nothing digital call",
        "description": (
            "A European cash-or-nothing digital call struck at 100.00 paying "
            "a fixed 10.00 cash amount if the 100.00 spot finishes above the "
            "strike at the 2026-01-15 expiry. Priced with the analytic "
            "European engine, which values the digital payoff directly via "
            "the Black calculator on both sides."
        ),
        "request": "equity/eqopt_eur_cash_or_nothing_call_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "cash-or-nothing digital", "call",
                      "analytic European engine"],
    },
    {
        "id": "eqopt_eur_asset_or_nothing_put_1y",
        "product": "equity_option",
        "family": "Equity",
        "title": "EUR 1Y European asset-or-nothing digital put",
        "description": (
            "A European asset-or-nothing digital put struck at 100.00 paying "
            "the underlying's value if the 100.00 spot finishes below the "
            "strike at the 2026-01-15 expiry. Priced with the analytic "
            "European engine on both sides, pinning the asset-or-nothing "
            "payoff branch."
        ),
        "request": "equity/eqopt_eur_asset_or_nothing_put_1y.json",
        "list_key": "options",
        "ql_pricer": "price_equity_option_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["European", "asset-or-nothing digital", "put",
                      "analytic European engine"],
    },

    # ------------------------------------------------------------------
    # Vol / Calibration — vol-surface sampling (compare="series": every
    # returned vol is checked element-wise) and calibration endpoints
    # (compare="fields": the calibrated parameters / fit statistics are
    # checked field by field). See README for what is deliberately deferred.
    # ------------------------------------------------------------------
    {
        "id": "volsample_swaption_atm_matrix_cube",
        "product": "sample_vol_surfaces",
        "family": "Vol / Calibration",
        "title": "Swaption ATM matrix sampled on an off-pillar cube",
        "description": (
            "A 3x3 lognormal ATM swaption vol matrix (1Y/2Y/5Y expiries x "
            "2Y/5Y/10Y tenors) sampled at a 3x3 query grid whose 18M expiry "
            "and 3Y expiry rows and 4Y tenor column all sit between the "
            "pillars, so every returned vol exercises the matrix's bilinear "
            "interpolation in option time and swap length. Exercise dates, "
            "spot-lagged swap starts and fixed-leg schedule end dates are "
            "generated from the swap index conventions on both sides."
        ),
        "request": "vol/volsample_swaption_atm_matrix_cube.json",
        "list_key": "results",
        "ql_pricer": "sample_vol_surfaces_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["swaption vols", "ATM matrix", "bilinear interpolation",
                      "off-pillar grid", "Cube output", "swap-index dates"],
    },
    {
        "id": "volsample_swaption_atm_matrix_normal_expiry_slice",
        "product": "sample_vol_surfaces",
        "family": "Vol / Calibration",
        "title": "Normal ATM matrix, ExpirySlice at a fixed tenor",
        "description": (
            "A normal (Bachelier) ATM swaption vol matrix (1Y/2Y/5Y x "
            "5Y/10Y) queried in ExpirySlice mode: the 10Y tenor column is "
            "selected by index and a fixed slice strike, returning one vol "
            "per expiry gridpoint (including an off-pillar 30M and an "
            "interpolated 4Y). Pins the slice selectors and the Normal vol "
            "type flowing through sampling."
        ),
        "request": "vol/volsample_swaption_atm_matrix_normal_expiry_slice.json",
        "list_key": "results",
        "ql_pricer": "sample_vol_surfaces_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["swaption vols", "normal vol type", "ExpirySlice",
                      "slice_tenor_index", "slice_strike",
                      "off-pillar expiries"],
    },
    {
        "id": "volsample_swaption_constant_cube",
        "product": "sample_vol_surfaces",
        "family": "Vol / Calibration",
        "title": "Constant swaption vol sampled over a strike cube",
        "description": (
            "A flat 20% lognormal swaption vol sampled over 2 expiries x 2 "
            "tenors x 3 strikes. The vol is strike- and node-independent by "
            "construction, so the case pins the cube flattening (expiry-"
            "major, then tenor, then strike — 12 points) and the constant-"
            "vol structure plumbing rather than any interpolation."
        ),
        "request": "vol/volsample_swaption_constant_cube.json",
        "list_key": "results",
        "ql_pricer": "sample_vol_surfaces_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["swaption vols", "constant vol", "strike axis",
                      "cube flattening order"],
    },
    {
        "id": "volsample_optionlet_constant_normal",
        "product": "sample_vol_surfaces",
        "family": "Vol / Calibration",
        "title": "Optionlet constant normal vol on a tenor grid",
        "description": (
            "A flat 80bp normal (Bachelier) optionlet vol — the only "
            "optionlet shape the wire accepts — sampled at 1Y/2Y/5Y grid "
            "dates and two strikes on the surface's own TARGET Modified "
            "Following conventions. Pins the Optionlet surface branch, its "
            "date-based sampling and the grid-convention resolution."
        ),
        "request": "vol/volsample_optionlet_constant_normal.json",
        "list_key": "results",
        "ql_pricer": "sample_vol_surfaces_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["optionlet vols", "constant normal vol 80bp",
                      "tenor grid dates", "two strikes"],
    },
    {
        "id": "volsample_equity_black_term_curve",
        "product": "sample_vol_surfaces",
        "family": "Vol / Calibration",
        "title": "Equity Black term-vol curve sampled off-pillar",
        "description": (
            "An equity Black vol term structure (18%/20%/22%/25% at "
            "3M/6M/1Y/2Y pillars, a BlackVarianceCurve linear in total "
            "variance with forced monotonicity) sampled at 2M, 9M and 18M "
            "grid dates — before the first pillar and between pillars — and "
            "two strikes (term vols are strike-independent). Pins the "
            "EquityBlack branch and genuine variance interpolation."
        ),
        "request": "vol/volsample_equity_black_term_curve.json",
        "list_key": "results",
        "ql_pricer": "sample_vol_surfaces_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "exercises": ["equity Black vols", "term structure",
                      "variance interpolation", "off-pillar dates"],
    },

    # ------------------------------------------------------------------
    # Vol / Calibration — Hull-White swaption model calibration
    # ------------------------------------------------------------------
    {
        "id": "hwcal_eur_atm_matrix_roundtrip",
        "product": "calibrate_swaption_model",
        "family": "Vol / Calibration",
        "title": "Hull-White round-trip: recover a=0.05, sigma=0.008",
        "description": (
            "Full two-parameter Hull-White calibration against a 2x2 ATM "
            "matrix (1Y/2Y into 5Y/7Y) whose market vols were generated "
            "from HullWhite(a=0.05, sigma=0.008) on the same curve, so the "
            "objective has one sharp, well-conditioned minimum: the "
            "calibration (Jamshidian helper pricing, implied-vol error, "
            "Levenberg-Marquardt from a=0.03/sigma=0.01) must round-trip "
            "the generating parameters and an ~1e-9 fit RMSE on both sides."
        ),
        "request": "vol/hwcal_eur_atm_matrix_roundtrip.json",
        "ql_pricer": "calibrate_swaption_model_ql",
        "tolerance": CALIBRATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["Hull-White", "calibrate a and sigma",
                      "parameter round-trip", "ATM matrix target",
                      "implied-vol error", "Jamshidian engine"],
    },
    {
        "id": "hwcal_eur_atm_matrix_sigma_only",
        "product": "calibrate_swaption_model",
        "family": "Vol / Calibration",
        "title": "Hull-White sigma-only fit to a market ATM matrix",
        "description": (
            "Sigma-only calibration (a fixed at 0.03 via calibrate_a=false, "
            "sent through the request-level calibration override) against a "
            "market-style 2x2 lognormal ATM matrix that no Hull-White model "
            "fits exactly. The one-dimensional problem is well-conditioned, "
            "so both sides converge to the same sigma and report the same "
            "irreducible fit RMSE. The grid falls back to the matrix's own "
            "expiries/tenors."
        ),
        "request": "vol/hwcal_eur_atm_matrix_sigma_only.json",
        "ql_pricer": "calibrate_swaption_model_ql",
        "tolerance": CALIBRATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["Hull-White", "sigma-only (calibrate_a=false)",
                      "request-level calibration override",
                      "matrix fallback grid", "nonzero fit RMSE"],
    },
    {
        "id": "hwcal_eur_constant_normal_sigma_only",
        "product": "calibrate_swaption_model",
        "family": "Vol / Calibration",
        "title": "Hull-White sigma-only fit to flat normal vols",
        "description": (
            "Sigma-only calibration against a flat 80bp normal (Bachelier) "
            "constant vol with an explicit 2x2 expiry/tenor grid in the "
            "model's calibration spec (constant surfaces carry no fallback "
            "grid). Normal vols switch the helper error metric to the "
            "price-error branch on both sides — the server's Normal/"
            "PriceError pairing — while the 1D problem stays "
            "well-conditioned."
        ),
        "request": "vol/hwcal_eur_constant_normal_sigma_only.json",
        "ql_pricer": "calibrate_swaption_model_ql",
        "tolerance": CALIBRATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["Hull-White", "sigma-only", "normal vol 80bp",
                      "price-error metric", "explicit calibration grid",
                      "constant vol target"],
    },
    {
        "id": "hwcal_eur_atm_matrix_sigma_only_fwd_basis_20bp",
        "product": "calibrate_swaption_model",
        "family": "Vol / Calibration",
        "title": "Hull-White sigma-only fit, Euribor projected 20bp over discount",
        "description": (
            "The sigma-only fit above with forwarding_curve_id naming a "
            "curve 20bp over the discount curve. The helpers' ATM strikes "
            "and Black prices already project on that curve; their model "
            "prices now do too: a forwarding curve other than the discount "
            "curve switches the helpers from Jamshidian to QuantLib's "
            "FdHullWhiteSwaptionEngine (default 100 x 100 grid) on both "
            "sides. Sigma moves from 0.00822 to 0.00870."
        ),
        "request": "vol/hwcal_eur_atm_matrix_sigma_only_fwd_basis_20bp.json",
        "ql_pricer": "calibrate_swaption_model_ql",
        "tolerance": CALIBRATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["Hull-White", "sigma-only",
                      "forwarding curve != discount curve",
                      "FdHullWhiteSwaptionEngine helpers", "ATM matrix target"],
    },

    # ------------------------------------------------------------------
    # Vol / Calibration — SABR swaption-cube calibration
    # ------------------------------------------------------------------
    {
        "id": "impfwd_synthetic_ndx_like_2026_09_30",
        "product": "calibrate_implied_forwards",
        "family": "Vol / Calibration",
        "title": "Implied forwards and dividends from a synthetic NDX-like quote sheet",
        "description": (
            "Weighted least-squares put-call-parity fit per expiry on a "
            "synthetic index option sheet (8 third-Friday expiries, 25 "
            "strikes from 70 % to 130 % of spot, exact Black mids with a 1 % "
            "bid/ask, generated by tests/tools/make_synthetic_quote_sheet.py "
            "from a stated spot, zero curve, dividend yield per expiry and "
            "smile). Compares the per-expiry forward, implied and curve "
            "discount factors, implied funding spread, implied dividend "
            "yield, fit residuals and quotes used, the plain forward table "
            "and the zero points of the returned dividend curve spec."
        ),
        "request": "implied_forwards/synthetic_ndx_like_2026-09-30.json",
        "ql_pricer": "calibrate_implied_forwards_ql",
        "tolerance": IMPLIED_FORWARDS_TOLERANCE,
        "compare": "fields",
        "exercises": ["implied forwards", "put-call parity", "weighted least squares",
                      "moneyness window", "implied dividend yield", "dividend curve spec"],
    },
    {
        "id": "volsurf_synthetic_svi_sheet_andreasen_huge",
        "product": "calibrate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Black vol surface from a synthetic SVI quote sheet, Andreasen-Huge",
        "description": (
            "Arbitrage-free Black surface by Andreasen-Huge local-vol "
            "interpolation (the engine's copy of QuantLib "
            "AndreasenHugeVolatilityInterpl in two stages: its fit to the "
            "prices, then the vega-weighted vol errors at the quotes started "
            "from it; cubic spline, calls and puts) from a synthetic index option sheet "
            "generated by tests/tools/make_synthetic_quote_sheet.py from a "
            "stated SSVI surface (rho -0.7, ATM vols 23 % to 21 % over 8 "
            "expiries), exact Black mids with a 1 % bid/ask: implied forwards "
            "fitted internally, out-of-the-money mids inverted to Black-76 vols, "
            "sampled on the model's own finite-difference strikes inside the "
            "output range and the expiries' regions (QuantLib "
            "Concentrating1dMesher). Compares the forwards, the quotes used "
            "per expiry, the grid strikes and every grid vol (the fit of the "
            "quotes is /validate-vol-surface's). The reference is QuantLib's "
            "class, which is the first stage: the model matches this sheet, "
            "so the second stage moves the surface only within the first "
            "stage's stopping tolerance (compared at 2e-4 in vol)."
        ),
        "request": "vol_surface/synthetic_svi_sheet_2026-09-30_andreasen_huge.json",
        "ql_pricer": "calibrate_vol_surface_ql",
        "tolerance": ANDREASEN_HUGE_TOLERANCE,
        "compare": "fields",
        "exercises": ["vol surface", "Andreasen-Huge", "implied vol", "quote sheet",
                      "BlackVolSpec output"],
    },
    {
        "id": "volsurf_synthetic_svi_sheet_andreasen_huge_bid_ask",
        "product": "calibrate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Black vol surface from a synthetic SVI quote sheet, Andreasen-Huge, BidAsk weighting",
        "description": (
            "The Andreasen-Huge request with weighting BidAsk: in the second "
            "stage each used quote is weighted by one over the square of its "
            "bid/ask spread in vol units. The response echoes the weighting. "
            "The model matches this sheet, so the surface does not depend on "
            "the weights: same reference (QuantLib's class, the first stage) "
            "and same comparison as the default row, at 2e-4 in vol."
        ),
        "request": "vol_surface/synthetic_svi_sheet_2026-09-30_andreasen_huge_bid_ask.json",
        "ql_pricer": "calibrate_vol_surface_ql",
        "tolerance": ANDREASEN_HUGE_TOLERANCE,
        "compare": "fields",
        "exercises": ["vol surface", "Andreasen-Huge", "BidAsk weighting", "implied vol"],
    },
    {
        "id": "volsurf_synthetic_svi_sheet_svi_per_expiry",
        "product": "calibrate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Black vol surface from a synthetic SVI quote sheet, SVI per expiry",
        "description": (
            "One raw SVI slice per expiry (QuantLib SviInterpolation, "
            "vega-weighted Levenberg-Marquardt, five free parameters) on the "
            "same synthetic SSVI sheet, Durrleman butterfly and wing-slope check, "
            "the calendar condition of the local vol between consecutive "
            "expiries (met by the generating surface: no refit), sampled on the "
            "default 41 x 8 grid, the slices also returned as an SviVolSpec "
            "payload. The fit recovers the generating slices to machine "
            "precision. Compares the forwards, the SVI parameters per expiry, "
            "the slices of the SVI payload, the grid strikes and every grid "
            "vol."
        ),
        "request": "vol_surface/synthetic_svi_sheet_2026-09-30_svi.json",
        "ql_pricer": "calibrate_vol_surface_ql",
        "tolerance": VOL_SURFACE_TOLERANCE,
        "compare": "fields",
        "exercises": ["vol surface", "SVI", "butterfly arbitrage check",
                      "calendar arbitrage check", "implied vol"],
    },
    {
        "id": "volsurf_synthetic_svi_sheet_svi_per_expiry_uniform",
        "product": "calibrate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Black vol surface from a synthetic SVI quote sheet, SVI per expiry, Uniform weighting",
        "description": (
            "The SVI-per-expiry request with weighting Uniform: every used "
            "quote has the same weight in the sum of squared vol errors "
            "(QuantLib SviInterpolation with equal weights instead of vega "
            "weights). The response echoes the weighting. Same comparison "
            "as the vega-weighted row: the forwards, the SVI parameters per "
            "expiry, the slices of the SVI payload, the grid strikes and "
            "every grid vol."
        ),
        "request": "vol_surface/synthetic_svi_sheet_2026-09-30_svi_uniform.json",
        "ql_pricer": "calibrate_vol_surface_ql",
        "tolerance": VOL_SURFACE_TOLERANCE,
        "compare": "fields",
        "exercises": ["vol surface", "SVI", "Uniform weighting", "implied vol"],
    },
    {
        "id": "volsurf_synthetic_svi_sheet_svi_per_expiry_bid_ask",
        "product": "calibrate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Black vol surface from a synthetic SVI quote sheet, SVI per expiry, BidAsk weighting",
        "description": (
            "The SVI-per-expiry request with weighting BidAsk: each used "
            "quote weighted by one over the square of its bid/ask spread in "
            "vol units, minimised by the engine's own Levenberg-Marquardt "
            "started from QuantLib's vega-weighted and equally weighted "
            "fits. The quotes of this sheet are exact SVI slices, so the "
            "minimiser does not depend on the weights: the reference is "
            "QuantLib's vega-weighted slice, after checking that it matches "
            "every used quote to 1e-8 in vol. Same comparison as the "
            "vega-weighted row."
        ),
        "request": "vol_surface/synthetic_svi_sheet_2026-09-30_svi_bid_ask.json",
        "ql_pricer": "calibrate_vol_surface_ql",
        "tolerance": VOL_SURFACE_TOLERANCE,
        "compare": "fields",
        "exercises": ["vol surface", "SVI", "BidAsk weighting", "implied vol"],
    },
    {
        "id": "volsurf_synthetic_svi_sheet_ssvi",
        "product": "calibrate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Black vol surface from a synthetic SVI quote sheet, eSSVI slices",
        "description": (
            "Method Ssvi on the same synthetic sheet, generated from an SSVI "
            "power law (rho = -0.7, psi = sqrt(theta)): one eSSVI slice per "
            "expiry fitted short to long, the quote nearest the money "
            "reproduced exactly, (rho, psi) under the butterfly and calendar "
            "conditions, so the slices are free of static arbitrage by "
            "construction. The reference is the generating surface (no Python "
            "port of the calibrator; the sheet is checked to be the "
            "generator's): compares the forwards, theta, rho and psi per "
            "expiry, the SsviVolSpec payload's slices and strike ranges and "
            "the grid sampled from the eSSVI surface."
        ),
        "request": "vol_surface/synthetic_svi_sheet_2026-09-30_ssvi.json",
        "ql_pricer": "calibrate_vol_surface_ql",
        "tolerance": VOL_SURFACE_TOLERANCE,
        "compare": "fields",
        "exercises": ["vol surface", "eSSVI", "SsviVolSpec", "butterfly arbitrage check",
                      "calendar arbitrage check", "implied vol"],
    },
    {
        "id": "volsurf_synthetic_spx_essvi_sheet_ssvi",
        "product": "calibrate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Black vol surface from a synthetic SPX-like eSSVI sheet, eSSVI slices",
        "description": (
            "Method Ssvi with BidAsk weighting and max_abs_log_moneyness 0.5 on "
            "an SPX-like sheet (spot 6000, flat 4 %, five expiries from one "
            "month to two years) generated from five eSSVI slices with their "
            "own rho and psi per expiry (from 16.5 % ATM, rho -0.75, psi 0.045 "
            "to 19.2 %, -0.65, 0.28). The fit returns the generating slices; "
            "same comparison as the SSVI power-law row."
        ),
        "request": "vol_surface/synthetic_spx_essvi_sheet_2026-10-21_ssvi.json",
        "ql_pricer": "calibrate_vol_surface_ql",
        "tolerance": VOL_SURFACE_TOLERANCE,
        "compare": "fields",
        "exercises": ["vol surface", "eSSVI", "SsviVolSpec", "BidAsk weighting",
                      "implied vol"],
    },
    {
        "id": "volval_scotia_ndx_grid",
        "product": "validate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Validate a forward-moneyness cubic grid against the synthetic Scotia NDX sheet",
        "description": (
            "/validate-vol-surface on the grid /calibrate-vol-surface returns "
            "for the synthetic Scotia NDX sheet (SviPerExpiry), on the note's "
            "own curves (USD_TSY, NDX_DIV): per expiry the curve forward and "
            "discount factor, the out-of-the-money quotes used, every quote's "
            "Black-76 price at the surface's own vol read through the "
            "CubicStrikeLinearTimeForwardMoneyness twin (rows linear in time "
            "at fixed forward moneyness against the grid's expiry_forwards), "
            "inside the bid/ask, and the fit "
            "totals; the arbitrage scan runs too (contract side)."
        ),
        "request": "vol_surface_validation/scotia_ndx_grid.json",
        "ql_pricer": "validate_vol_surface_ql",
        "tolerance": VOL_SURFACE_TOLERANCE,
        "compare": "fields",
        "exercises": ["surface validation", "vanilla repricing", "Black-76", "quote sheet",
                      "CubicStrikeLinearTimeForwardMoneyness", "band summary"],
    },
    {
        "id": "volval_scotia_ndx_ssvi",
        "product": "validate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Validate an eSSVI payload against the synthetic Scotia NDX sheet",
        "description": (
            "The SsviVolSpec payload the Ssvi method returns on the same "
            "sheet, read as the pricers read it (the eSSVI slices with the "
            "model's own time interpolation and reference forward): the "
            "per-quote Black-76 fit compared field for field with the Python "
            "twin of the surface."
        ),
        "request": "vol_surface_validation/scotia_ndx_ssvi.json",
        "ql_pricer": "validate_vol_surface_ql",
        "tolerance": VOL_SURFACE_TOLERANCE,
        "compare": "fields",
        "exercises": ["surface validation", "eSSVI", "SsviVolSpec", "Black-76"],
    },
    {
        "id": "volval_scotia_ndx_vendor_constant_vol_simulation",
        "product": "validate_vol_surface",
        "family": "Vol / Calibration",
        "title": "Validate a vendor-style flat 20 % vol against the Scotia NDX sheet, with Monte Carlo",
        "description": (
            "A constant 20 % Black vol (as a vendor feed might supply) "
            "validated against the synthetic Scotia NDX smile: the fit is "
            "outside the spread almost everywhere (verdict fail), and the "
            "simulation prices every quote by Monte Carlo (2048 Sobol paths, "
            "exact lognormal steps between the expiries) on the engine's own "
            "random stream: compares the fit and every quote's Monte Carlo "
            "price and standard error with the Python twin of the path engine."
        ),
        "request": "vol_surface_validation/scotia_ndx_vendor_constant_vol.json",
        "ql_pricer": "validate_vol_surface_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["surface validation", "Monte Carlo repricing", "constant vol",
                      "same-stream parity"],
    },
    # ------------------------------------------------------------------
    # Correlation / Calibration — correlation matrices from price histories
    # (compare="fields": the matrix, the sample correlation, the shrinkage
    # and eigenvalue report, the counts and the realised vols)
    # ------------------------------------------------------------------
    {
        "id": "corr_ndx_rty_one_year_daily_log_no_shrinkage",
        "product": "calibrate_correlation",
        "family": "Correlation / Calibration",
        "title": "NDX / RTY correlation from one year of daily closes, no shrinkage",
        "description": (
            "Historical correlation of the Nasdaq-100 and the Russell 2000 "
            "from 253 daily closes (2025-09-29 to 2026-09-30, index closes "
            "from Yahoo Finance history pages): inner join on dates, daily "
            "log returns, sample correlation (the 0.747 the Scotia "
            "structured-note example is booked with), no shrinkage, "
            "eigenvalue floor not needed. Compares the returned "
            "CorrelationMatrixSpec values, the sample correlation, the "
            "shrinkage target and intensity, the smallest eigenvalues, the "
            "observation counts and the Act/252 realised volatilities."
        ),
        "request": "correlation/ndx_rut_closes_2025-09-29_to_2026-09-30.json",
        "ql_pricer": "calibrate_correlation_ql",
        "tolerance": CORRELATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["historical correlation", "log returns", "date alignment",
                      "realised volatility", "correlation spec"],
    },
    {
        "id": "corr_ndx_rty_spx_one_year_ledoit_wolf",
        "product": "calibrate_correlation",
        "family": "Correlation / Calibration",
        "title": "NDX / RTY / SPX correlation with Ledoit-Wolf shrinkage",
        "description": (
            "Three index series (Nasdaq-100, Russell 2000, S&P 500) over a "
            "365-calendar-day window back from 2026-10-19 (251 common "
            "closes), daily log returns, Ledoit-Wolf (2004) shrinkage toward "
            "the constant-correlation target. Compares the shrunk matrix, "
            "the unshrunk sample correlation, the target and the intensity, "
            "the eigenvalue report, the counts (closes outside the window "
            "dropped per series) and the realised volatilities."
        ),
        "request": "correlation/ndx_rty_spx_closes_2025-10-17_to_2026-10-19.json",
        "ql_pricer": "calibrate_correlation_ql",
        "tolerance": CORRELATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["historical correlation", "Ledoit-Wolf shrinkage",
                      "constant-correlation target", "window", "correlation spec"],
    },
    {
        "id": "sabrcal_eur_2x2_beta_fixed_exact_fit",
        "product": "calibrate_swaption_vol",
        "family": "Vol / Calibration",
        "title": "SABR per-node calibration, 3-strike exact fit",
        "description": (
            "Per-node SABR calibration of a 2x2 (1Y/2Y into 5Y/10Y) smile "
            "cube quoted at three strike spreads (-100/0/+100bp) with beta "
            "fixed at 0.5: three free parameters against three points, so "
            "every node fits exactly (per-node RMSE 0) at interior "
            "parameters. Compares the per-node forwards, the calibrated "
            "alpha/beta/rho/nu grids, the Hagan ATM vols and the fit RMSEs."
        ),
        "request": "vol/sabrcal_eur_2x2_beta_fixed_exact_fit.json",
        "ql_pricer": "calibrate_swaption_vol_ql",
        "tolerance": CALIBRATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["SABR calibrate", "beta fixed 0.5", "exact fit",
                      "per-node forwards", "alpha/rho/nu grids"],
    },
    {
        "id": "sabrcal_eur_2x2_5strike_roundtrip",
        "product": "calibrate_swaption_vol",
        "family": "Vol / Calibration",
        "title": "SABR round-trip: 5-strike smiles from known parameters",
        "description": (
            "The same 2x2 cube quoted at five strike spreads whose vols "
            "were generated from known interior SABR parameters (alpha "
            "0.040-0.046, rho -0.25 to -0.18, nu 0.30-0.35, beta 0.5) at "
            "the curve's own forwards: the per-node fits are overdetermined "
            "(5 points, 3 free parameters) yet recover the generating "
            "parameters, leaving only the 1e-8 vol-rounding residual. Pins "
            "the calibrator against a known answer."
        ),
        "request": "vol/sabrcal_eur_2x2_5strike_roundtrip.json",
        "ql_pricer": "calibrate_swaption_vol_ql",
        "tolerance": CALIBRATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["SABR calibrate", "parameter round-trip",
                      "overdetermined fit", "5 strike spreads",
                      "interior parameters"],
    },
    {
        "id": "sabrcal_eur_2x2_5strike_vega_weighted",
        "product": "calibrate_swaption_vol",
        "family": "Vol / Calibration",
        "title": "SABR round-trip with vega-weighted smile fit",
        "description": (
            "The 5-strike round-trip cube refit with "
            "vega_weighted_smile_fit=true, so the per-node objective "
            "weights residuals by Black vega instead of equally. On "
            "SABR-consistent data the fit still recovers the generating "
            "parameters (to ~1e-7), pinning the vega-weighting flag through "
            "the calibrator on both sides."
        ),
        "request": "vol/sabrcal_eur_2x2_5strike_vega_weighted.json",
        "ql_pricer": "calibrate_swaption_vol_ql",
        "tolerance": CALIBRATION_TOLERANCE,
        "compare": "fields",
        "exercises": ["SABR calibrate", "vega-weighted fit",
                      "parameter round-trip", "5 strike spreads"],
    },

    # ------------------------------------------------------------------
    # Bonds — zero-coupon (single redemption, no schedule)
    # ------------------------------------------------------------------
    {
        "id": "zcb_eur_1y_par",
        "product": "zero_coupon_bond",
        "family": "Bonds",
        "title": "EUR 1Y zero-coupon bond redeemed at par",
        "description": (
            "Short-dated zero-coupon bond: a single 100% redemption on 1m "
            "face one year out (TARGET, Following), discounted on the EUR "
            "deposit+swap curve. No coupons and no schedule — the only "
            "cashflow is the maturity redemption, so the NPV is just the "
            "discounted face amount."
        ),
        "request": "bonds/zcb_eur_1y_par.json",
        "list_key": "bonds",
        "ql_pricer": "price_zero_coupon_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["zero-coupon bond", "par redemption", "1Y maturity",
                      "TARGET", "deposit+swap curve"],
    },
    {
        "id": "zcb_eur_10y_discount",
        "product": "zero_coupon_bond",
        "family": "Bonds",
        "title": "EUR 10Y zero-coupon bond at a discount",
        "description": (
            "Long-dated zero-coupon bond: a single 100% redemption on 1m "
            "face ten years out (TARGET, Modified Following, explicit issue "
            "date), discounted on a ~3% EUR curve so it prices at a deep "
            "discount to par. Exercises the long end of the discount curve "
            "and the optional issue_date / redemption fields."
        ),
        "request": "bonds/zcb_eur_10y_discount.json",
        "list_key": "bonds",
        "ql_pricer": "price_zero_coupon_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["zero-coupon bond", "deep discount", "10Y maturity",
                      "explicit issue date", "curve long end"],
    },

    # ------------------------------------------------------------------
    # Zero-coupon swaps — single fixed cashflow vs single compounded float
    # ------------------------------------------------------------------
    {
        "id": "zcs_eur_payer_fixed_payment",
        "product": "zero_coupon_swap",
        "family": "Zero Coupon Swaps",
        "title": "EUR 5Y zero-coupon swap, payer, fixed-payment form",
        "description": (
            "Zero-coupon swap paying a single known fixed cashflow of "
            "170,000 at maturity against one compounded Euribor 6M cashflow "
            "on 1m base nominal (TARGET, Modified Following, 2025-01-17 to "
            "2030-01-17). The fixed payment sits above the swap's fair "
            "payment, so the payer of fixed is underwater. Discounted and "
            "projected on the single EUR deposit+swap curve."
        ),
        "request": "zero_coupon_swap/zcs_eur_payer_fixed_payment.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["zero-coupon swap", "payer", "fixed-payment form",
                      "Euribor6M compounded", "single curve"],
    },
    {
        "id": "zcs_eur_receiver_fixed_rate",
        "product": "zero_coupon_swap",
        "family": "Zero Coupon Swaps",
        "title": "EUR 5Y zero-coupon swap, receiver, fixed-rate form",
        "description": (
            "The receiver side quoted in the fixed-rate form: a 3.20% fixed "
            "rate compounded over the 5Y life under a 30/360 day count "
            "(N^FIX = N[(1+R)^alpha - 1]) against one compounded Euribor 6M "
            "cashflow on 1m base nominal. The implied fixed payment is above "
            "the fair payment, so the receiver of fixed is ahead. Exercises "
            "the fixed-rate constructor and its day-count-driven compounding."
        ),
        "request": "zero_coupon_swap/zcs_eur_receiver_fixed_rate.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["zero-coupon swap", "receiver", "fixed-rate form",
                      "30/360 compounding", "sign flip"],
    },
    {
        "id": "zcs_eur_payer_at_fair_payment",
        "product": "zero_coupon_swap",
        "family": "Zero Coupon Swaps",
        "title": "EUR 5Y zero-coupon swap, payer at the fair payment",
        "description": (
            "The same payer trade struck at the swap's fair fixed payment "
            "(165,098.6955), so both legs have equal present value and the "
            "NPV is zero. Pins the fair-payment solve end to end: the fixed "
            "payment that makes the contract par reproduces a ~0 NPV on both "
            "the server and the QuantLib reference."
        ),
        "request": "zero_coupon_swap/zcs_eur_payer_at_fair_payment.json",
        "list_key": "swaps",
        "ql_pricer": "price_zero_coupon_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["zero-coupon swap", "payer", "fair fixed payment",
                      "par NPV", "fixed-payment form"],
    },
    {
        "id": "cfrb_eur_8y_5pct_call_100_itm",
        "product": "callable_fixed_rate_bond",
        "family": "Callable Bonds",
        "title": "EUR 8Y 5% callable bond, single call at 100 (deep in the money)",
        "description": (
            "High-coupon (5% annual 30/360) 8Y EUR bond on a ~3% curve, so the "
            "straight bond trades well above par (NPV 1,127,246.83). A single "
            "issuer call at a clean 100 in 2029 is deep in the issuer's favour, "
            "so the Hull-White tree (a=0.03, sigma=0.01, 500 steps) prices the "
            "callable at 1,065,161.03 — 62,085.81 below the straight bond, the "
            "value of the embedded call."
        ),
        "request": "callable_bonds/cfrb_eur_8y_5pct_call_100_itm.json",
        "list_key": "bonds",
        "ql_pricer": "price_callable_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["callable bond", "in-the-money call", "Hull-White tree",
                      "callable below straight", "explicit HW params"],
    },
    {
        "id": "cfrb_eur_8y_5pct_call_115_otm",
        "product": "callable_fixed_rate_bond",
        "family": "Callable Bonds",
        "title": "EUR 8Y 5% callable bond, single call at 115 (out of the money)",
        "description": (
            "The same 5% premium bond, but the single 2029 call is struck at a "
            "clean 115 — above the bond's premium price, so the call almost "
            "never bites. The callable prices at 1,123,370.51, only 3,876.33 "
            "below the straight bond (1,127,246.83): an out-of-the-money call "
            "leaves the bond close to the plain fixed-rate value."
        ),
        "request": "callable_bonds/cfrb_eur_8y_5pct_call_115_otm.json",
        "list_key": "bonds",
        "ql_pricer": "price_callable_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["callable bond", "out-of-the-money call",
                      "callable near straight", "Hull-White tree"],
    },
    {
        "id": "cfrb_eur_8y_5pct_multi_call_step",
        "product": "callable_fixed_rate_bond",
        "family": "Callable Bonds",
        "title": "EUR 8Y 5% callable bond, 3-date step-down call schedule",
        "description": (
            "The 5% premium bond with a three-date American-style call ladder "
            "(2029 at 102, 2030 at 101, 2031 at 100.5). The multi-date "
            "callability lets the issuer redeem at the most favourable of the "
            "stepping prices, pricing the callable at 1,076,386.15 — 50,860.68 "
            "below the straight bond. Exercises a multi-entry CallabilitySchedule."
        ),
        "request": "callable_bonds/cfrb_eur_8y_5pct_multi_call_step.json",
        "list_key": "bonds",
        "ql_pricer": "price_callable_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["callable bond", "multi-date call schedule",
                      "step-down call prices", "Hull-White tree"],
    },
    {
        "id": "cfrb_eur_8y_2pct_put_98",
        "product": "callable_fixed_rate_bond",
        "family": "Callable Bonds",
        "title": "EUR 8Y 2% puttable bond, single put at 98",
        "description": (
            "Low-coupon (2% annual 30/360) 8Y EUR bond on the same ~3% curve, "
            "so the straight bond trades at a discount (NPV 917,757.88). A "
            "single bondholder put at a clean 98 in 2029 lets the holder sell "
            "the bond back above its market value, raising the puttable price "
            "to 955,355.35 — 37,597.47 ABOVE the straight bond, the value of "
            "the embedded put."
        ),
        "request": "callable_bonds/cfrb_eur_8y_2pct_put_98.json",
        "list_key": "bonds",
        "ql_pricer": "price_callable_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["puttable bond", "in-the-money put",
                      "puttable above straight", "Hull-White tree"],
    },
    # ------------------------------------------------------------------
    # Bonds — stub-period control (Schedule.first_date / next_to_last_date)
    # ------------------------------------------------------------------
    {
        "id": "frb_eur_5y_short_first_coupon",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y bond with a SHORT first coupon (2-month stub)",
        "description": (
            "The at-par 5Y EUR bond (3.10% annual 30/360) but issued mid-period: "
            "Backward date generation with a first_date two months after the "
            "effective date creates a short first coupon (2025-01-17 to "
            "2025-03-17). Exercises Schedule.first_date — the first coupon "
            "accrues over ~2 months instead of a full year, so it is visibly "
            "smaller than the regular annual coupons."
        ),
        "request": "bonds/frb_eur_5y_short_first_coupon.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["short first coupon", "Schedule.first_date",
                      "Backward generation", "annual 30/360"],
    },
    {
        "id": "frb_eur_5y_long_first_coupon",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y bond with a LONG first coupon (18-month stub)",
        "description": (
            "The same 5Y EUR bond with a long first coupon: Backward date "
            "generation with a first_date 18 months after the effective date "
            "(2025-01-17 to 2026-07-17), so the first coupon accrues over ~18 "
            "months and is visibly larger than the regular annual coupons. "
            "Exercises the long-stub side of Schedule.first_date."
        ),
        "request": "bonds/frb_eur_5y_long_first_coupon.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["long first coupon", "Schedule.first_date",
                      "Backward generation", "annual 30/360"],
    },
    {
        "id": "frb_eur_5y_short_last_coupon",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y bond with a SHORT last coupon (next_to_last_date)",
        "description": (
            "The 5Y EUR bond with a short final coupon: Forward date "
            "generation with a next_to_last_date three months before "
            "termination (2029-10-17 to 2030-01-17). Exercises "
            "Schedule.next_to_last_date — the last coupon accrues over ~3 "
            "months while the earlier coupons stay on the regular annual grid."
        ),
        "request": "bonds/frb_eur_5y_short_last_coupon.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["short last coupon", "Schedule.next_to_last_date",
                      "Forward generation", "annual 30/360"],
    },
    {
        "id": "frb_eur_5y_stub_on_grid_control",
        "product": "fixed_rate_bond",
        "family": "Bonds",
        "title": "EUR 5Y bond, stub dates on the regular grid (neutrality control)",
        "description": (
            "Neutrality control for stub-period pass-through: the at-par 5Y EUR "
            "bond carries first_date=2026-01-17 and next_to_last_date="
            "2029-01-17, both landing exactly on the regular annual grid, so "
            "the resulting schedule and NPV are identical to the no-stub "
            "baseline (frb_eur_5y_at_par_annual_30360). Proves the new fields "
            "are inert when placed on-grid."
        ),
        "request": "bonds/frb_eur_5y_stub_on_grid_control.json",
        "list_key": "bonds",
        "ql_pricer": "price_fixed_rate_bond_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["stub dates on grid", "pass-through neutrality",
                      "first_date + next_to_last_date", "annual 30/360"],
    },
    {
        "id": "irs_eur_5y_short_first_both_legs",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap with a short first period on both legs",
        "description": (
            "The baseline 5Y EUR payer swap (fixed 30/360 annual vs Euribor 6M) "
            "with a short first period on both legs: Forward date generation "
            "with a first_date two months after the effective date "
            "(2025-01-17 to 2025-03-17) applied identically to the fixed and "
            "floating schedules. Exercises Schedule.first_date on a swap where "
            "both legs share the same stub anchor."
        ),
        "request": "ir_swaps/irs_eur_5y_short_first_both_legs.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["short first period", "Schedule.first_date",
                      "both legs stubbed", "payer swap"],
    },

    # ------------------------------------------------------------------
    # Per-request calendar holiday overrides (calendar_overrides)
    #
    # Each case sends added_holidays / removed_holidays for one or more
    # calendars; the reference applies the same overrides to native QuantLib
    # (and restores the global calendar state afterwards). "differs_from"
    # names the no-override twin: test_override_case_differs_from_twin
    # asserts the server's result moves by more than "min_twin_gap" (or, for
    # exact cases, is simply not equal), proving the override is not inert.
    # ------------------------------------------------------------------
    {
        "id": "cal_hol_target_2025_overrides_added_removed",
        "product": "calendar_holidays",
        "family": "Calendars",
        "title": "TARGET holidays 2025 with one added and one removed holiday",
        "description": (
            "The TARGET 2025 holiday list with calendar_overrides adding "
            "2025-06-16 (an ordinary Monday) as a holiday and removing "
            "Labour Day 2025-05-01: the list gains the added date and loses "
            "the removed one, still six weekday holidays but a different six."
        ),
        "request": "calendar/cal_hol_target_2025_overrides_added_removed.json",
        "list_key": "dates",
        "ql_pricer": "calendar_holidays_ql",
        "compare": "exact",
        "differs_from": "cal_hol_target_2025",
        "exercises": ["calendar_overrides", "added holiday",
                      "removed holiday", "holidays", "TARGET"],
    },
    {
        "id": "cal_adv_target_10bd_over_easter_overrides",
        "product": "calendar_advance",
        "family": "Calendars",
        "title": "TARGET: advance 10 business days across an overridden Easter",
        "description": (
            "2025-04-14 advanced by 10 business days on TARGET with Good "
            "Friday 2025-04-18 and Easter Monday 2025-04-21 removed as "
            "holidays and 2025-04-23 added: the count now skips one holiday "
            "instead of two and lands on 2025-04-29 rather than 2025-04-30."
        ),
        "request": "calendar/cal_adv_target_10bd_over_easter_overrides.json",
        "list_key": "advanced_date",
        "ql_pricer": "calendar_advance_ql",
        "compare": "exact",
        "differs_from": "cal_adv_target_10bd_over_easter",
        "exercises": ["calendar_overrides", "added holiday",
                      "removed holidays", "advance", "10 business days",
                      "TARGET"],
    },
    {
        "id": "cal_bd_uk_easter_2025_overrides_two_calendars",
        "product": "calendar_business_days",
        "family": "Calendars",
        "title": "UK business days over Easter 2025, two calendars overridden",
        "description": (
            "Business days 2025-04-14 to 2025-04-25 on the UnitedKingdom "
            "calendar while the request overrides TWO calendars: "
            "UnitedKingdom (2025-04-23 added, Easter Monday 2025-04-21 "
            "removed) and TARGET (2025-04-24 added, Good Friday 2025-04-18 "
            "removed). Only the UnitedKingdom entry may show: 04-21 becomes "
            "a business day and 04-23 drops out, while 04-18 stays a UK "
            "holiday and 04-24 stays a UK business day — an override never "
            "leaks onto a calendar it does not name."
        ),
        "request": "calendar/cal_bd_uk_easter_2025_overrides_two_calendars.json",
        "list_key": "dates",
        "ql_pricer": "calendar_business_days_ql",
        "compare": "exact",
        "exercises": ["calendar_overrides", "two calendars overridden",
                      "no cross-calendar leak", "business days",
                      "UnitedKingdom", "TARGET"],
    },
    {
        "id": "curves_eur_depo_swap_df_zero_overrides_settlement_holiday",
        "product": "bootstrap_curves",
        "family": "Curves",
        "title": "EUR deposit+swap curve with the spot date made a holiday",
        "description": (
            "The baseline EUR deposit+swap curve (as of 2025-01-15) with "
            "TARGET overrides: 2025-01-17, the two-day spot date of every "
            "helper, is added as a holiday so all pillars start from "
            "2025-01-20, and Easter Monday 2025-04-21 is removed so the 3M "
            "deposit now matures on it instead of rolling to 04-22. Discount "
            "factors and zero rates must match native QuantLib bootstrapped "
            "under the same overrides, and differ from the no-override twin."
        ),
        "request": "curves/curves_eur_depo_swap_df_zero_overrides_settlement_holiday.json",
        "list_key": "results",
        "ql_pricer": "bootstrap_curves_ql",
        "tolerance": SERIES_TOLERANCE,
        "compare": "series",
        "differs_from": "curves_eur_depo_swap_df_zero_tenor_grid",
        "min_twin_gap": 1e-6,
        "exercises": ["calendar_overrides", "added holiday on spot date",
                      "removed holiday on a pillar date",
                      "deposit+swap bootstrap", "discount factors",
                      "zero rates continuous", "TARGET"],
    },
    {
        "id": "irs_eur_5y_payer_overrides_added_payment_holidays",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap with payment dates made holidays",
        "description": (
            "The baseline 5Y EUR payer swap with two TARGET holidays added: "
            "2025-07-17 (the first floating payment / second reset date, "
            "which rolls to 07-18) and 2030-01-17 (the maturity of both legs "
            "and the 5Y curve pillar, which rolls to 01-18 and lengthens the "
            "last coupons). Curve helpers, index and schedules all see the "
            "same overridden calendar, as in native QuantLib."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_overrides_added_payment_holidays.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "differs_from": "irs_eur_5y_payer_fixed_30360_vs_euribor6m",
        "min_twin_gap": 1.0,
        "exercises": ["calendar_overrides", "added holidays",
                      "payment date moved", "maturity date moved", "payer",
                      "TARGET"],
    },
    {
        "id": "irs_eur_5y_payer_uk_schedules_target_curve",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap: UK-calendar schedules on a TARGET curve",
        "description": (
            "The baseline 5Y EUR payer swap with both leg schedules rolled "
            "on the UnitedKingdom calendar while the curve helpers and the "
            "Euribor 6M index stay on TARGET — two different calendars in "
            "one request. No-override twin of the two-calendar override case."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_uk_schedules_target_curve.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "exercises": ["mixed calendars", "UnitedKingdom schedules",
                      "TARGET curve helpers", "payer"],
    },
    {
        "id": "irs_eur_5y_payer_uk_schedules_target_curve_overrides_both",
        "product": "vanilla_swap",
        "family": "IR Swaps",
        "title": "EUR 5Y payer swap: overrides on both calendars it uses",
        "description": (
            "UK-calendar schedules on a TARGET curve, with one override per "
            "calendar: UnitedKingdom gains 2030-01-17 (the swap maturity "
            "rolls to 01-18; the TARGET curve pillars do not move) and "
            "TARGET gains 2027-01-18 (the 2Y helper pillar rolls to 01-19; "
            "the UK schedules do not move). Each override reaches exactly "
            "the dates built on its own calendar."
        ),
        "request": "ir_swaps/irs_eur_5y_payer_uk_schedules_target_curve_overrides_both.json",
        "list_key": "swaps",
        "ql_pricer": "price_vanilla_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "differs_from": "irs_eur_5y_payer_uk_schedules_target_curve",
        "min_twin_gap": 1.0,
        "exercises": ["calendar_overrides", "two calendars overridden",
                      "schedule calendar vs helper calendar",
                      "UnitedKingdom", "TARGET", "payer"],
    },
    {
        "id": "ois_usd_3y_payer_sofr_overrides_added_removed",
        "product": "ois_swap",
        "family": "IR Swaps",
        "title": "USD 3Y payer OIS vs SOFR with an added and a removed holiday",
        "description": (
            "The 3Y SOFR OIS on the US government-bond calendar with Martin "
            "Luther King Day 2026-01-19 removed (the first annual schedule "
            "date, 01-17 being a Saturday, now rolls to 01-19 instead of "
            "01-20, and SOFR compounds over that day) and 2027-01-19 added "
            "(the second schedule date rolls on to 01-20). Schedules, the "
            "overnight fixing calendar and the OIS curve helpers all see the "
            "same overrides."
        ),
        "request": "ir_swaps/ois_usd_3y_payer_sofr_overrides_added_removed.json",
        "list_key": "swaps",
        "ql_pricer": "price_ois_swap_ql",
        "tolerance": DEFAULT_TOLERANCE,
        "differs_from": "ois_usd_3y_payer_sofr",
        "min_twin_gap": 0.05,
        "exercises": ["calendar_overrides", "added holiday",
                      "removed holiday", "OIS", "SOFR",
                      "UnitedStatesGovernmentBond"],
    },
    # ------------------------------------------------------------------
    # FX forwards — outright forwards off an FX spot + two discount curves
    # ------------------------------------------------------------------
    {
        "id": "fx_forward_eurusd_6m_buy_eur",
        "product": "fx_forward",
        "family": "FX",
        "title": "EUR/USD 6M forward, buy 10m EUR at 1.0950, NPV in USD",
        "description": (
            "Baseline outright: buy EUR 10m six months forward at 1.0950 "
            "against the EUR/USD spot 1.0850 (T+2 on the joint TARGET + US "
            "settlement calendar, spot date 2025-01-17). The EUR leg is "
            "discounted on the USD-collateralised EUR curve (FX swaps + "
            "cross-currency basis) and the USD leg on USD SOFR OIS, so the "
            "fair forward at the 6M pillar reprices the market point "
            "1.0850 + 0.01310 = 1.09810; the contract rate sits below it and "
            "the buyer of EUR is in the money. Compares npv, fair forward, "
            "points and both leg PVs with the reference's discount-factor "
            "algebra on the same curves."
        ),
        "request": "fx_forward/fx_forward_eurusd_6m_buy_eur.json",
        "ql_pricer": "price_fx_forward_ql",
        "tolerance": FX_FORWARD_TOLERANCE,
        "compare": "fields",
        "exercises": ["FX forward", "BuyBase", "EUR/USD", "reporting in quote ccy",
                      "collateral-adjusted discounting", "fair forward at an FX swap pillar"],
    },
    {
        "id": "fx_forward_eurusd_6m_sell_eur",
        "product": "fx_forward",
        "family": "FX",
        "title": "EUR/USD 6M forward, the same trade sold",
        "description": (
            "The sold side of the baseline: sell EUR 10m at 1.0950. Everything "
            "else is identical, so npv and both leg PVs are the exact negatives "
            "of the buy case while the fair forward and the forward points are "
            "unchanged (they are market quantities, not positions)."
        ),
        "request": "fx_forward/fx_forward_eurusd_6m_sell_eur.json",
        "ql_pricer": "price_fx_forward_ql",
        "tolerance": FX_FORWARD_TOLERANCE,
        "compare": "fields",
        "exercises": ["FX forward", "SellBase", "sign flip", "EUR/USD"],
    },
    {
        "id": "fx_forward_eurusd_6m_buy_eur_reported_in_eur",
        "product": "fx_forward",
        "family": "FX",
        "title": "EUR/USD 6M forward, NPV reported in EUR",
        "description": (
            "The baseline buy with reporting_currency EUR: the USD leg is "
            "converted at the as-of exchange rate X = S * DF_USD(spot) / "
            "DF_EUR(spot) (the FxSwapRateHelper identity), so npv_EUR * X "
            "equals the USD-reported npv. The leg PVs stay in their own "
            "currencies."
        ),
        "request": "fx_forward/fx_forward_eurusd_6m_buy_eur_reported_in_eur.json",
        "ql_pricer": "price_fx_forward_ql",
        "tolerance": FX_FORWARD_TOLERANCE,
        "compare": "fields",
        "exercises": ["FX forward", "reporting in base ccy", "as-of exchange rate"],
    },
    {
        "id": "fx_forward_eurusd_1y_on_market",
        "product": "fx_forward",
        "family": "FX",
        "title": "EUR/USD 1Y forward struck on-market (spot + 1Y points)",
        "description": (
            "Buy EUR 10m one year forward at 1.11202 = spot 1.0850 + the 1Y "
            "FX swap points 0.02702 the EUR curve was bootstrapped from. The "
            "maturity is given as Saturday 2026-01-17 and rolls on the joint "
            "calendar past the US holiday to 2026-01-20, the 1Y pillar date, "
            "so the contract rate equals the fair forward and the NPV is zero "
            "to bootstrap accuracy (an on-market forward)."
        ),
        "request": "fx_forward/fx_forward_eurusd_1y_on_market.json",
        "ql_pricer": "price_fx_forward_ql",
        "tolerance": FX_FORWARD_TOLERANCE,
        "compare": "fields",
        "exercises": ["FX forward", "zero NPV at the fair forward",
                      "maturity rolled on the joint calendar", "1Y FX swap pillar"],
    },
    {
        "id": "fx_forward_eurusd_6m_buy_eur_spot_quote_id",
        "product": "fx_forward",
        "family": "FX",
        "title": "EUR/USD 6M forward, spot through an Fx quote",
        "description": (
            "The baseline buy with the EUR/USD spot carried in pricing.quotes "
            "as an Fx-type quote and referenced by quote_id from the "
            "FxSpotSpec (the rate bump never shifts an Fx quote). Must price "
            "identically to the inline spot."
        ),
        "request": "fx_forward/fx_forward_eurusd_6m_buy_eur_spot_quote_id.json",
        "ql_pricer": "price_fx_forward_ql",
        "tolerance": FX_FORWARD_TOLERANCE,
        "compare": "fields",
        "exercises": ["FX forward", "spot by quote_id", "Fx quote type"],
    },
    {
        "id": "fx_forward_usdjpy_3m_sell_usd",
        "product": "fx_forward",
        "family": "FX",
        "title": "USD/JPY 3M forward, sell 5m USD at 153.80, NPV in JPY",
        "description": (
            "A pair whose quote amounts are ~150x the base ones: sell USD 5m "
            "three months forward at 153.80 against spot 155.00 (T+2 on the "
            "joint US settlement + Japan calendar), USD leg on SOFR OIS, JPY "
            "leg on a TONA OIS curve. JPY rates far below USD rates put the "
            "fair forward below the spot (negative points); the seller of USD "
            "at 153.80 is short against a lower fair forward."
        ),
        "request": "fx_forward/fx_forward_usdjpy_3m_sell_usd.json",
        "ql_pricer": "price_fx_forward_ql",
        "tolerance": FX_FORWARD_TOLERANCE,
        "compare": "fields",
        "exercises": ["FX forward", "USD/JPY", "Japan calendar", "negative forward points",
                      "SellBase", "TONA OIS discounting"],
    },
    # ------------------------------------------------------------------
    # Cross-currency swaps — two legs in two currencies, principal exchanges
    # ------------------------------------------------------------------
    {
        "id": "xccy_eur_fixed_vs_usd_sofr_5y_payer_usd",
        "product": "cross_currency_swap",
        "family": "FX",
        "title": "EUR/USD 5Y cross-currency swap, pay EUR 2.55% fixed vs USD SOFR, NPV in USD",
        "description": (
            "Baseline fixed/float: pay 2.55% annual 30/360 on 10m EUR, receive "
            "SOFR compounded quarterly Act/360 on 10.85m USD (= 10m x spot "
            "1.0850), both principal exchanges, 5Y from the spot date "
            "2025-01-17. The EUR leg is discounted on the USD-collateralised "
            "EUR curve (FX swaps + cross-currency basis), the USD leg on USD "
            "SOFR OIS, and the EUR leg is converted at the as-of rate "
            "X = S * DF_USD(spot) / DF_EUR(spot). The SOFR leg with its "
            "exchanges is a par floater (NPV ~ 0); the fixed rate sits above "
            "the fair rate (~2.107%), so the payer's NPV is negative. Compares "
            "npv, both legs' NPVs in their currencies and in USD, the fair rate "
            "and the as-of rate with the reference's cash-flow algebra. The legs "
            "are SwapLeg entries: pay_receive, currency, the shared notional / "
            "schedule / day counter / payment conventions on the leg, "
            "coupons_type/coupons (FixedCoupons / OvernightCoupons with the OIS "
            "averaging conventions), exchange flags and curves."
        ),
        "request": "cross_currency_swap/xccy_eur_fixed_vs_usd_sofr_5y_payer_usd.json",
        "ql_pricer": "price_cross_currency_swap_ql",
        "tolerance": CROSS_CURRENCY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["cross-currency swap", "SwapLeg", "FixedCoupons vs OvernightCoupons",
                      "EUR/USD", "both principal exchanges", "fair rate",
                      "reporting in quote ccy", "collateral-adjusted discounting"],
    },
    {
        "id": "xccy_eur_fixed_vs_usd_sofr_5y_payer_eur",
        "product": "cross_currency_swap",
        "family": "FX",
        "title": "EUR/USD 5Y cross-currency swap, the baseline reported in EUR",
        "description": (
            "The baseline with reporting_currency EUR: the USD leg is converted "
            "with 1/X, the leg NPVs in their own currencies are unchanged and "
            "npv_EUR * X equals the USD-reported npv. Same fair rate."
        ),
        "request": "cross_currency_swap/xccy_eur_fixed_vs_usd_sofr_5y_payer_eur.json",
        "ql_pricer": "price_cross_currency_swap_ql",
        "tolerance": CROSS_CURRENCY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["cross-currency swap", "reporting in base ccy", "as-of exchange rate"],
    },
    {
        "id": "xccy_eur_fixed_at_fair_rate_vs_usd_sofr_5y",
        "product": "cross_currency_swap",
        "family": "FX",
        "title": "EUR/USD 5Y cross-currency swap struck at its fair rate (NPV zero)",
        "description": (
            "The baseline with the fixed rate set to the reported fair_rate "
            "(2.1067689937...%): the NPV is zero to rounding and the reported "
            "fair rate is the contract rate. Shows the fair-rate definition "
            "(the rate that zeroes the total NPV holding the SOFR leg and "
            "every exchange fixed) through the API rather than by linear "
            "extrapolation."
        ),
        "request": "cross_currency_swap/xccy_eur_fixed_at_fair_rate_vs_usd_sofr_5y.json",
        "ql_pricer": "price_cross_currency_swap_ql",
        "tolerance": CROSS_CURRENCY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["cross-currency swap", "zero NPV at the fair rate", "fair rate round trip"],
    },
    {
        "id": "xccy_usd_sofr_vs_eur_estr_minus15bp_5y_both_exchanges",
        "product": "cross_currency_swap",
        "family": "FX",
        "title": "USD SOFR vs EUR ESTR - 15 bp 5Y basis swap, both exchanges, NPV in USD",
        "description": (
            "Float/float: pay SOFR compounded quarterly on 10.85m USD, receive "
            "ESTR compounded quarterly minus 15 bp on 10m EUR, both principal "
            "exchanges, 5Y from the spot date. Leg conventions are those of "
            "the collateral curve's 5Y CrossCcyBasisHelper (ESTR - 17 bp vs "
            "SOFR), so the fair spread on the EUR leg reproduces the pillar's "
            "-17 bp (to the helper's constant-notional convention, ~1e-8); "
            "struck at -15 bp the EUR receiver is 2 bp better off and the NPV "
            "is positive. Compares npv, leg NPVs, the fair spread and the "
            "as-of rate."
        ),
        "request": "cross_currency_swap/xccy_usd_sofr_vs_eur_estr_minus15bp_5y_both_exchanges.json",
        "ql_pricer": "price_cross_currency_swap_ql",
        "tolerance": CROSS_CURRENCY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["cross-currency swap", "float vs float", "compounded overnight both legs",
                      "fair spread", "fair spread reprices the basis pillar", "negative spread"],
    },
    {
        "id": "xccy_usd_sofr_vs_eur_estr_minus15bp_5y_final_exchange_only",
        "product": "cross_currency_swap",
        "family": "FX",
        "title": "USD SOFR vs EUR ESTR - 15 bp 5Y basis swap, final exchange only",
        "description": (
            "The float/float swap without the initial principal exchange on "
            "either leg: each leg's NPV moves by exactly the PV of its initial "
            "notional flow (N x DF(spot date)) and the fair spread leaves the "
            "basis pillar. The twin of the both-exchanges case."
        ),
        "request": "cross_currency_swap/xccy_usd_sofr_vs_eur_estr_minus15bp_5y_final_exchange_only.json",
        "ql_pricer": "price_cross_currency_swap_ql",
        "tolerance": CROSS_CURRENCY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["cross-currency swap", "final exchange only", "exchange flags"],
    },
    {
        "id": "xccy_usd_fixed_vs_eur_euribor3m_5y_receiver_eur",
        "product": "cross_currency_swap",
        "family": "FX",
        "title": "USD 4.10% fixed vs EUR Euribor 3M 5Y cross-currency swap, received, NPV in EUR",
        "description": (
            "The fixed leg in the spot's quote currency: receive 4.10% "
            "semiannual 30/360 on 10.85m USD (discounted on USD SOFR OIS), pay "
            "Euribor 3M quarterly Act/360 on 10m EUR (projected off the EUR "
            "ESTR OIS curve for the example, discounted on the collateral "
            "curve), both exchanges, reported in EUR: the USD leg is converted "
            "with 1/X. An IBOR floating leg (one fixing per period, zero-vol "
            "Black pricer) next to the compounded overnight legs of the other "
            "cases; fair rate on the USD leg."
        ),
        "request": "cross_currency_swap/xccy_usd_fixed_vs_eur_euribor3m_5y_receiver_eur.json",
        "ql_pricer": "price_cross_currency_swap_ql",
        "tolerance": CROSS_CURRENCY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["cross-currency swap", "fixed leg in the quote currency", "IborCoupons",
                      "fixed leg received", "reporting in base ccy", "fair rate"],
    },
    # ------------------------------------------------------------------
    # Commodities — commodity swaps on futures and spot prices
    # ------------------------------------------------------------------
    {
        "id": "commodity_swap_synthetic_benchmark_fixed_vs_futures_and_spot",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic 12-month swap, 61.00 fixed vs front-month futures (roll 0, roll 2) and vs a spot price",
        "description": (
            "Three swaps on one synthetic market (as-of 2026-11-13): 10,000 per "
            "month from November 2026 to October 2027, 61.00 paid fixed against "
            "the front futures month read to its last trading date, against the "
            "front month rolled two pricing days before it, and against a spot "
            "price interpolated linearly between monthly forward points. "
            "Pricing calendar WeekendsOnly plus nine own pricing_holidays, nine "
            "past fixings in the first period, payment five US business days "
            "after each period end, dated discount factors. The request of the "
            "contract test's pinned reference values."
        ),
        "request": "commodity_swap/synthetic_benchmark_fixed_vs_futures_and_spot.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "fixed vs futures", "fixed vs spot",
                      "roll_days_before_expiry", "past fixings", "pricing_holidays",
                      "fair fixed price", "deltas"],
    },
    {
        "id": "commodity_swap_synthetic_fixed_vs_front_month_monthly_partly_elapsed",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic five-month swap, 60.50 fixed received vs the front futures month, first month partly elapsed",
        "description": (
            "Receive 60.50 fixed, pay the average of the front futures month on "
            "5,000 per calendar month from November 2026 to March 2027. On the "
            "valuation date (13 November) nine pricing days of November are "
            "fixings, the rest read today's prices; the contract rolls on each "
            "month's last trading date. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_fixed_vs_front_month_monthly_partly_elapsed.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "fixed received", "monthly periods",
                      "partly elapsed period", "realised / expected average"],
    },
    {
        "id": "commodity_swap_synthetic_fixed_vs_front_month_roll2_mid_month_start",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic swap from 16 November, front month rolled two pricing days before its last trading date",
        "description": (
            "Monthly periods from 16 November 2026 to April 2027: the first "
            "period is the balance of November (16-30). The floating leg reads "
            "the front month until two pricing days before its last trading "
            "date (18 November for the December month, last traded 20 November) "
            "and the next month from the following pricing day. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_fixed_vs_front_month_roll2_mid_month_start.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "roll_days_before_expiry 2",
                      "balance-of-month first period", "generated periods cut to the start date"],
    },
    {
        "id": "commodity_swap_synthetic_fixed_vs_second_nearby_monthly",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic six-month swap on the second nearby futures month",
        "description": (
            "Pay 61.00 fixed against the average of the second nearby month "
            "(nearby 2: the month after the front month) from December 2026 to "
            "May 2027, roll 0. Every pricing day reads today's prices. "
            "Synthetic data."
        ),
        "request": "commodity_swap/synthetic_fixed_vs_second_nearby_monthly.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "nearby 2", "monthly periods", "futures deltas by month"],
    },
    {
        "id": "commodity_swap_synthetic_fixed_vs_spot_backward_forward_flat_and_linear",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic swaps on spot prices: BackwardFlat monthly prices, ForwardFlat mid-month prices, Linear",
        "description": (
            "Three swaps paying 60.00 fixed against a spot price from November "
            "2026 to March 2027. BackwardFlat: one price per month on its last "
            "day, a day reads the next point on or after it (the October point "
            "is never read; extrapolate_flat false). ForwardFlat: points on the "
            "15th, a day reads the last point on or before it, the valuation "
            "day held flat before the first point. Linear: straight line in "
            "days between points. Past days read the spot fixings. Synthetic "
            "data."
        ),
        "request": "commodity_swap/synthetic_fixed_vs_spot_backward_forward_flat_and_linear.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "spot price", "BackwardFlat", "ForwardFlat", "Linear",
                      "extrapolate_flat", "spot deltas by point"],
    },
    {
        "id": "commodity_swap_synthetic_futures_vs_spot_plus_spread",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic floating vs floating swap: front futures month received vs spot price + 0.25 paid",
        "description": (
            "Receive the front futures month, pay the spot price plus 0.25, "
            "10,000 per month from January to June 2027. Each leg averages over "
            "its own pricing days. Reports fair_spread, the spread on leg 2 "
            "that zeroes the NPV, and deltas to both the futures months and the "
            "spot points. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_futures_vs_spot_plus_spread.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "float vs float", "spread", "fair spread",
                      "futures and spot deltas"],
    },
    {
        "id": "commodity_swap_synthetic_explicit_periods_per_pricing_day",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic swap on explicit periods with per-period quantities and prices, quantity per pricing day",
        "description": (
            "Four explicit periods (December, January, 1-15 March, 16 March-30 "
            "April; February left out) with one quantity per pricing day for "
            "each period (1,000 / 1,200 / 800 / 1,500) and one fixed price per "
            "period (60.00 / 60.50 / 61.00 / 61.25) against the front futures "
            "month. The fixed leg counts the pricing days of the floating leg's "
            "period with the same dates. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_explicit_periods_per_pricing_day.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "explicit periods", "gap between periods",
                      "PerPricingDay", "per-period quantities", "per-period fixed prices"],
    },
    {
        "id": "commodity_swap_synthetic_fixed_vs_front_month_quarterly",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic quarterly swap from 15 January to 30 September 2027",
        "description": (
            "Quarterly periods (calendar quarters, the first cut to start on 15 "
            "January): 30,000 per quarter, 61.25 fixed against the front "
            "futures month, paid two US business days after each quarter end, "
            "ModifiedFollowing. Each quarter averages over 51 to 64 pricing "
            "days across three or four contract months. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_fixed_vs_front_month_quarterly.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "quarterly periods", "payment lag 2", "ModifiedFollowing"],
    },
    {
        "id": "commodity_swap_synthetic_own_pricing_holidays",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic swap priced on two contracts that differ only by two own pricing holidays",
        "description": (
            "The same December 2026-January 2027 swap (1,000 per pricing day, "
            "60.50 fixed vs the front month) on a contract and on a copy with "
            "24 and 31 December added to pricing_holidays: the copy's December "
            "has 20 pricing days instead of 22, which changes the quantity, the "
            "average and the NPV. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_own_pricing_holidays.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "pricing_holidays", "pricing-day count", "PerPricingDay"],
    },
    {
        "id": "commodity_swap_synthetic_pricing_calendar_override",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic swap with a holiday added to the pricing calendar through calendar_overrides",
        "description": (
            "pricing.calendar_overrides adds 4 January 2027 to WeekendsOnly, "
            "the contract's pricing calendar: January has 18 pricing days (the "
            "contract's own holidays 1 and 18 January and the override). 1,000 "
            "per pricing day, 60.50 fixed vs the front month. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_pricing_calendar_override.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "calendar_overrides", "pricing calendar", "PerPricingDay"],
    },
    {
        "id": "commodity_swap_synthetic_flows_paid_before_valuation_dropped",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic swap whose first two periods are paid on or before the valuation date",
        "description": (
            "Explicit periods October, 1-6 November, 7-30 November and December "
            "2026, paid four US business days after each period end: October is "
            "paid on 5 November and 1-6 November on the valuation date (13 "
            "November), so both are left out (no flow, no price read: October "
            "has no fixings in the request). One quantity per period is still "
            "given for all four periods. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_flows_paid_before_valuation_dropped.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "flows paid before the valuation date",
                      "flow paid on the valuation date", "per-period quantities"],
    },
    {
        "id": "commodity_swap_synthetic_futures_vs_spot_common_pricing",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic futures against spot, without and with common pricing",
        "description": (
            "The same floating/floating swap twice: each leg on its own pricing "
            "days, then common_pricing (only the days both the futures contract and "
            "the spot price publish; the spot has three extra days off). Synthetic "
            "data."
        ),
        "request": "commodity_swap/synthetic_futures_vs_spot_common_pricing.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "two floating legs", "common pricing"],
    },
    {
        "id": "commodity_swap_synthetic_fixed_vs_averaging_contract_one_price_per_period",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic swaps on a calendar-month averaging contract, one price per period",
        "description": (
            "observation OnePricePerPeriod: each period reads the month of its last "
            "day on the earlier of the payment date and that month's last trading "
            "date; the October period reads its final settlement (a fixing), mid- "
            "month periods read on their payment dates. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_fixed_vs_averaging_contract_one_price_per_period.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "averaging contract", "one price per period", "fixings"],
    },
    {
        "id": "commodity_swap_synthetic_fixed_vs_contract_built_from_quotes_in_request",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic swaps on a contract built in the request from average quotes",
        "description": (
            "pricing.commodity.curve_builds: the contract is built from a pinned "
            "month and eleven monthly average quotes inside the swap request; the "
            "response adds the NPV's sensitivity to every quote. Synthetic data."
        ),
        "request": "commodity_swap/synthetic_fixed_vs_contract_built_from_quotes_in_request.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "curve builds in the request", "quote deltas"],
    },
    {
        "id": "commodity_swap_synthetic_two_month_fixed_vs_front_month",
        "product": "commodity_swap",
        "family": "Commodities",
        "title": "Synthetic two-month swap, the documentation example",
        "description": (
            "The complete request of the commodity swap section of docs/http-"
            "api.md: December 2026 and January 2027, 10,000 per month, 60.50 "
            "fixed paid against the front futures month, three discount "
            "factors, three contract months. Flows without observations. "
            "Synthetic data."
        ),
        "request": "commodity_swap/synthetic_two_month_fixed_vs_front_month.json",
        "ql_pricer": "price_commodity_swap_ql",
        "tolerance": COMMODITY_SWAP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity swap", "documentation example", "flows without observations"],
    },
    {
        "id": "build_commodity_curves_synthetic_linear_gaps",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic futures contract with gaps, filled linearly in days between last trading dates",
        "description": (
            "Thirteen live months (December 2026 to December 2027) of which "
            "five are quoted (60.00, 60.40, 61.00, 61.50, 62.10); the eight "
            "others are filled on the straight line between the surrounding "
            "quotes, placed on their last trading dates, in calendar days. The "
            "November month expired before the valuation date (13 November) and "
            "comes back without a price; fixings, pricing calendar and pricing "
            "holidays come back as sent. The request of the documentation "
            "example. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_linear_gaps.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "Linear", "expired month",
                      "fixings and holidays echoed", "months[].source"],
    },
    {
        "id": "build_commodity_curves_synthetic_backward_and_forward_flat",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic futures contract filled BackwardFlat and ForwardFlat",
        "description": (
            "The same five quotes (December, March, June, September, December) "
            "completed twice in one request: BackwardFlat (a missing month "
            "takes the next quote) and ForwardFlat (the previous quote). Two "
            "builds, results in request order. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_backward_and_forward_flat.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "BackwardFlat", "ForwardFlat", "two builds"],
    },
    {
        "id": "build_commodity_curves_synthetic_extrapolate_flat_both_ends",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic futures contract with missing months before and after the quotes, held flat",
        "description": (
            "Three quotes (February, April and August 2027) as of 20 November "
            "2026: the December month, last traded on the valuation date and so "
            "still live, and January take the February quote; September to "
            "December take the August quote (extrapolate_flat); March, May, "
            "June and July are linear between the quotes. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_extrapolate_flat_both_ends.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "extrapolate_flat",
                      "month last traded on the valuation date", "Linear"],
    },
    {
        "id": "build_commodity_curves_synthetic_log_linear",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic futures contract with gaps, filled LogLinear",
        "description": (
            "The five quotes of the Linear example (December, January, March, "
            "June and December) with the eight other live months filled on a "
            "straight line in log price between the neighbouring quotes, on the "
            "axis of the last trading dates in calendar days / 365. Every "
            "quoted price must be positive. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_log_linear.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "LogLinear"],
    },
    {
        "id": "build_commodity_curves_synthetic_kruger_cubic",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic futures contract with gaps, filled KrugerCubic",
        "description": (
            "The same five quotes filled with a cubic through all of them that "
            "limits overshoot: the slope at a quote is the harmonic mean of the "
            "two neighbouring slopes (0 where they change sign), at the first "
            "and last quote (3 x end slope - next slope) / 2. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_kruger_cubic.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "KrugerCubic", "global cubic"],
    },
    {
        "id": "build_commodity_curves_synthetic_natural_cubic_flat_after_last_quote",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic futures contract filled NaturalCubic, flat after the last quote",
        "description": (
            "Five quotes from December 2026 to September 2027 filled with the "
            "natural cubic spline through all of them (continuous second "
            "derivative, 0 at both end quotes; it can overshoot between "
            "quotes). October to December 2027 lie after the last quote and "
            "take it (extrapolate_flat): the spline is never continued. "
            "Synthetic data."
        ),
        "request": "commodity_curve/synthetic_natural_cubic_flat_after_last_quote.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "NaturalCubic", "extrapolate_flat"],
    },
    {
        "id": "build_commodity_curves_synthetic_average_quotes_months_and_quarter_unique",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic average quotes: January 50, February 52, Q1 53 determine March",
        "description": (
            "A contract whose months expire on the last pricing day of their own "
            "calendar month, so a calendar month reads one contract month. One-month "
            "average quotes for January (50) and February (52) and a first-quarter "
            "quote (53) paid monthly and discounted: three equations, three months, "
            "one solution. March is 57.0246, not 57: the quarter weighs its months by "
            "their discount factors. Weights and sensitivities included. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_average_quotes_months_and_quarter_unique.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "average quotes", "Unique",
                      "quarter quote paid monthly", "include_details"],
    },
    {
        "id": "build_commodity_curves_synthetic_average_quotes_quarter_flat_and_smooth",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic average quotes: January 50 and Q1 53, completed Flat and Smooth",
        "description": (
            "January and the first quarter only: three months, two equations. Flat "
            "gives February and March one price (54.5076); Smooth puts the three "
            "months on a line in time (52.8382, 56.1832). Both reprice the quarter exactly. "
            "Synthetic data."
        ),
        "request": "commodity_curve/synthetic_average_quotes_quarter_flat_and_smooth.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "average quotes", "Underdetermined",
                      "rule Flat", "rule Smooth"],
    },
    {
        "id": "build_commodity_curves_synthetic_average_quotes_monthly_strip",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic monthly average quotes on a futures strip: one price and eleven quotes",
        "description": (
            "The swap examples' contract with only January 2027 priced (60.40) and "
            "eleven one-month average quotes, December 2026 to October 2027: each "
            "calendar month reads two contract months, so the quotes chain through "
            "the strip and determine February to December 2027. The quotes were made "
            "from a known strip, which comes back. Independent reference values in "
            "tests/contract/data/commodity/curve_build_reference_values.json. Synthetic "
            "data."
        ),
        "request": "commodity_curve/synthetic_average_quotes_monthly_strip.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_STRIP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "average quotes", "chained monthly quotes",
                      "independent reference values"],
    },
    {
        "id": "build_commodity_curves_synthetic_average_quotes_monthly_strip_rounded_fragile",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "The same strip with the quotes rounded to cents: a fragile build",
        "description": (
            "The previous build with every quote rounded to the cent. The solve is "
            "exact and reprices every quote, but the back months swing from 42.62 to "
            "100.84: a month price moves up to ~8,000 times a change in a quote "
            "(max_sensitivity). Shown on purpose: a strip bootstrapped from chained "
            "monthly averages is ill-conditioned. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_average_quotes_monthly_strip_rounded_fragile.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_STRIP_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "average quotes", "ill-conditioned",
                      "max_sensitivity"],
    },
    {
        "id": "build_commodity_curves_synthetic_fully_priced_identity",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic futures contract with every month priced: the build returns it unchanged",
        "description": (
            "Every month quoted, the expired November month included, and no "
            "interpolation given (none is needed): the response contract equals "
            "the request's and every live month is reported Quoted. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_fully_priced_identity.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "identity", "interpolation not needed"],
    },
    {
        "id": "build_commodity_curves_synthetic_spot_monthly_strip_three_readings",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic spot price from monthly average quotes, three readings",
        "description": (
            "A spot price built from one-month average quotes, one point per month, "
            "the first pinned: Linear and BackwardFlat on month ends, ForwardFlat "
            "on month starts. Each build reprices its quotes exactly. Synthetic "
            "data."
        ),
        "request": "commodity_curve/synthetic_spot_monthly_strip_three_readings.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "spot price build", "average quotes",
                      "Linear", "BackwardFlat", "ForwardFlat"],
    },
    {
        "id": "build_commodity_curves_synthetic_spot_quarter_flat_and_smooth",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic spot price: a month and a quarter quote, completed Flat and Smooth",
        "description": (
            "Fewer quotes than points: rule Flat gives the points of the same "
            "quotes one price, rule Smooth minimises the second divided differences "
            "on the date axis. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_spot_quarter_flat_and_smooth.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "spot price build", "Underdetermined",
                      "rule Flat", "rule Smooth"],
    },
    {
        "id": "build_commodity_curves_synthetic_spot_redundant_quarter_and_flat_tail",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic spot price: a consistent quarter quote reported Redundant, tail held flat",
        "description": (
            "A quarter quote equal to the average its months already give is "
            "reported Redundant; a point after the last quote is filled flat "
            "(extrapolate_flat). Synthetic data."
        ),
        "request": "commodity_curve/synthetic_spot_redundant_quarter_and_flat_tail.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "spot price build", "Redundant",
                      "extrapolate_flat"],
    },
    {
        "id": "build_commodity_curves_synthetic_basis_full_strip",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic basis contract: every month quoted as a basis to another contract",
        "description": (
            "A contract priced month by month as the same month of a base contract "
            "in the same request plus a basis quote; the base is built first. "
            "Synthetic data."
        ),
        "request": "commodity_curve/synthetic_basis_full_strip.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "basis", "SameMonth"],
    },
    {
        "id": "build_commodity_curves_synthetic_basis_gaps_linear_on_the_basis",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic basis contract with gaps: the basis is interpolated, then the base added",
        "description": (
            "Three basis quotes among seven months: the missing months take the "
            "basis interpolated Linear on the last-trading-date axis (held flat "
            "outside), plus their base price. The basis entry comes before its base "
            "in the request. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_basis_gaps_linear_on_the_basis.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "basis", "Linear", "extrapolate_flat",
                      "build order"],
    },
    {
        "id": "build_commodity_curves_synthetic_basis_month_average",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic averaging basis: basis to the calendar-month average of the base front month",
        "description": (
            "Each month's base price is the average of the base contract's front "
            "month (roll on expiry) over the pricing days of that calendar month, "
            "the November fixings included. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_basis_month_average.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "basis", "MonthAverage", "fixings"],
    },
    {
        "id": "build_commodity_curves_synthetic_basis_with_average_quote_on_top",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic basis contract: two basis quotes and an average quote solved on top",
        "description": (
            "January and March are basis quotes; a one-month average quote solves "
            "February and is repriced exactly. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_basis_with_average_quote_on_top.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "basis", "average quotes"],
    },
    {
        "id": "build_commodity_curves_synthetic_spot_basis_by_date_with_spread_quote",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic spot price built as a basis to another spot price, with a spread quote",
        "description": (
            "Basis quotes on three month-end points, December quoted as an average "
            "spread to the base (versus_base); the other points filled on their "
            "basis. Synthetic data."
        ),
        "request": "commodity_curve/synthetic_spot_basis_by_date_with_spread_quote.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "spot price build", "basis", "spread quote"],
    },
    {
        "id": "build_commodity_curves_synthetic_basis_quarter_spread_to_base",
        "product": "build_commodity_curves",
        "family": "Commodities",
        "title": "Synthetic basis contract with a quarter quoted as a spread of averages",
        "description": (
            "Basis quotes on two months and the first quarter quoted as this "
            "contract's front-month average minus the base's, completed Smooth. "
            "Synthetic data."
        ),
        "request": "commodity_curve/synthetic_basis_quarter_spread_to_base.json",
        "ql_pricer": "build_commodity_curves_ql",
        "tolerance": COMMODITY_CURVE_TOLERANCE,
        "compare": "fields",
        "exercises": ["commodity curve build", "basis", "spread quote", "rule Smooth"],
    },
    # ------------------------------------------------------------------
    # Structured Notes — worst-of autocallables on index baskets, Monte Carlo
    # on the engine's own random stream
    # ------------------------------------------------------------------
    {
        "id": "structured_note_bnp_quad_index_classic_autocall_xs2741509801",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "BNP Quad Index Classic Autocall June 2025 (XS2741509801), seasoned, 4 assets, 65 536 paths",
        "description": (
            "Worst-of autocallable on SMI, SPX, SX5E and NKY in USD: eleven "
            "semi-annual observations with a 100 % autocall trigger paying a "
            "7 % snowball coupon (memory, paid only on call), 60 % European "
            "capital barrier with 1-for-1 loss, SOFR OIS discounting plus a "
            "100 bp funding spread. Three indices are quanto (CHF, EUR, JPY "
            "curves, FX spots and vols, index/FX correlations). Valued on "
            "2026-10-21 after one accrual-only period and one missed "
            "observation resolved from historical levels (memory carried "
            "0.14). Sobol + Brownian bridge, antithetic, 65 536 paths, grid = "
            "the ten future observation dates. Every market number is a "
            "placeholder (see the examples README): a parity case, not a "
            "valuation."
        ),
        "request": "structured_note/bnp_quad_index_classic_autocall_xs2741509801.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "worst-of autocall", "snowball coupon", "quanto",
                      "seasoning from historical levels", "OIS discounting + funding spread",
                      "Sobol Brownian bridge", "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_santander_quad_index_low_hurdle_autocall_xs3109492564",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Santander Quad Index Low Hurdle Autocall August 2025 (XS3109492564), seasoned, 4 assets, 65 536 paths",
        "description": (
            "The quarterly sibling: twenty-one observations with a 100 % "
            "autocall trigger and a 2.5 % snowball coupon, and at the final "
            "observation an 80 % low hurdle (coupon_trigger with no call) "
            "before the 60 % European barrier. Three accrual-only periods and "
            "one missed observation precede the valuation date (memory "
            "carried 0.10). Twenty future observations, dimension 80 of the "
            "Sobol bridge sequence. Placeholder market data."
        ),
        "request": "structured_note/santander_quad_index_low_hurdle_autocall_xs3109492564.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "low hurdle final coupon", "quarterly observations",
                      "quanto", "seasoning from historical levels",
                      "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_synthetic_two_asset_worst_of_flat_vol_autocall",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Synthetic two-index worst-of autocall, flat vols, rho 0.7, 1024 paths",
        "description": (
            "The smallest wire-valid note: two USD indices (flat 25 % and 30 % "
            "vols, correlation 0.7, flat 2 % / 1 % dividend yields) on a flat "
            "4 % USD curve with a 50 bp funding spread, worst-of, four "
            "semi-annual 100 % autocalls paying 5 % snowball coupons, 70 % "
            "European barrier, no past events. 1024 Sobol + bridge antithetic "
            "paths: a fast case that pins the random stream, the antithetic "
            "pairing and the standard errors. Generated by two_asset_request() "
            "in tests/contract/structured_note_parity_test.py."
        ),
        "request": "structured_note/synthetic_two_asset_worst_of_flat_vol_autocall.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "worst-of", "flat vols", "no seasoning",
                      "antithetic pairs", "standard errors", "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_synthetic_quanto_index_on_surface_autocall",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Synthetic quanto index on a strike x expiry surface, local vol, 4096 paths",
        "description": (
            "A EUR index on a skewed strike x expiry surface quanto'd into a USD "
            "note next to a flat-vol USD index, 252 steps per year. The EUR "
            "index's Dupire local vol is derived on its own EUR curve and "
            "dividend curve and its quanto drift -rho sigma_loc(t, S_t) "
            "sigma_FX(t) is read at the simulated level on every step; the "
            "reference reproduces the log-Euler steps by hand on the same "
            "stream. Generated by quanto_surface_example_request() in "
            "tests/contract/structured_note_parity_test.py."
        ),
        "request": "structured_note/synthetic_quanto_index_on_surface_autocall.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "quanto", "local vol", "path-dependent quanto drift",
                      "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_synthetic_two_asset_funding_curve_scrambled_sobol",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Synthetic two-index worst-of on a funding curve, scrambled Sobol, 16 scrambles",
        "description": (
            "The two-index worst-of note discounted on a separate funding "
            "curve (flat 5.2 %) while the indices drift on the 4 % note curve, "
            "priced on 16 independent Owen scrambles (QuantLib "
            "Burley2020SobolBrownianBridgeRsg) of 256 paths each: the price is "
            "the mean of the replicate means and its standard error their "
            "standard deviation over 4. Generated by "
            "funding_curve_scrambled_request() in "
            "tests/contract/structured_note_parity_test.py."
        ),
        "request": "structured_note/synthetic_two_asset_funding_curve_scrambled_sobol.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "funding curve", "scrambled Sobol",
                      "randomised quasi-Monte Carlo standard error",
                      "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_scotia_autocallable_trigger_ndx_rty_us06419jme72",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Bank of Nova Scotia autocallable trigger notes on NDX/RTY (real market data, issuer value 973.52)",
        "description": (
            "A public SEC-filed note (CUSIP 06419JME7) priced on primary-source "
            "market data as of its 2026-09-30 trade date: Treasury par curve, "
            "VXN/RVX closes as flat vols, one-year historical correlation 0.747, "
            "QQQ/IWM trailing dividend yields, no funding spread. One 100 % "
            "autocall at year one with a 14.75 % premium, 75 % European trigger "
            "and 250 % upside participation at maturity. The filing states the "
            "issuer's initial estimated value, 973.52 per 1,000; the engine gives "
            "965.6 +/- 0.4 (see examples/data/structured_note/README.md)."
        ),
        "request": "structured_note/scotia_autocallable_trigger_ndx_rty_us06419jme72.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "worst-of", "upside participation", "real market data",
                      "issuer estimated value", "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_scotia_autocallable_trigger_ndx_rty_synthetic_surface",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Scotia Autocallable Trigger Notes on NDX/RTY under synthetic strike x expiry vol surfaces (Dupire local vol)",
        "description": (
            "The Scotia request with its flat VXN/RVX vols replaced by SYNTHETIC "
            "Black surfaces for NDX and RTY: SVI slices calibrated by "
            "/calibrate-vol-surface from the generator's svi_scotia_ndx and "
            "svi_scotia_rty presets (SSVI, rho -0.7 / -0.65, written on the "
            "note's own spots, Treasury curve and dividend yields), 41 strikes x "
            "8 expiries each, read CubicStrikeLinearTime (a natural cubic spline "
            "of total variance in log-strike per expiry, linear in time). The "
            "surfaces make the simulation Dupire local vol on 252 steps per year "
            "(edge-clamped, constant strike extrapolation); 2048 Sobol paths "
            "with Brownian bridge and antithetic variates (the quotes the "
            "surfaces came from are repriced through the same local vol by "
            "/validate-vol-surface). Shows the shape of a surface-priced note; "
            "the price is not a market value. Same-stream Monte Carlo parity on "
            "every reported scalar (the reference evaluates the cubic slices and "
            "QuantLib's Dupire stencil in Python)."
        ),
        "request": "structured_note/scotia_autocallable_trigger_ndx_rty_us06419jme72_with_synthetic_surface.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "worst-of", "strike x expiry vol surface",
                      "CubicStrikeLinearTime", "Dupire local vol", "steps_per_year",
                      "synthetic surface from option quotes",
                      "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_scotia_autocallable_trigger_ndx_rty_synthetic_svi",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Scotia Autocallable Trigger Notes on NDX/RTY under synthetic SVI slices (SviVolSpec payload, Dupire local vol)",
        "description": (
            "The same Scotia request with the two calibrations returned as "
            "SviVolSpec payloads instead of grids: the eight fitted raw SVI "
            "slices per index (a, b, sigma, rho, m about the fitted forward), "
            "linear in total variance between expiries at fixed forward "
            "moneyness (time_interpolation LinearTotalVarianceForwardMoneyness, "
            "the forward ln-linear through the spot and the slices' forwards; "
            "since 0.16.10), the exact surfaces the "
            "synthetic sheets were generated from. Dupire local vol on 252 steps "
            "per year (no strike edge: the formula is global), 2048 Sobol paths "
            "with Brownian bridge and antithetic variates. Synthetic vols; the "
            "price is not a market value. Same-stream Monte Carlo parity on "
            "every reported scalar (the reference evaluates the SVI slices and "
            "QuantLib's Dupire stencil in Python)."
        ),
        "request": "structured_note/scotia_autocallable_trigger_ndx_rty_us06419jme72_with_synthetic_svi.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "worst-of", "SVI slices", "SviVolSpec",
                      "Dupire local vol", "steps_per_year", "synthetic surface from option quotes",
                      "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_synthetic_ndx_rty_5y_autocall_svi_flat_local_vol",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Five-year worst-of autocall on NDX/RTY beyond the last SVI slice (local_vol_time_extrapolation FlatLocalVol)",
        "description": (
            "A hypothetical five-year version of the Scotia structure (annual "
            "100 % autocall dates with a growing premium, 75 % European "
            "barrier, upside at maturity) on the same synthetic SVI slices, "
            "whose last expiry is 2027-12-17: the note runs almost four years "
            "beyond the surface. Both surfaces set local_vol_time_extrapolation "
            "FlatLocalVol, so the Dupire local vol is held at its value 0.001 "
            "years before the last slice for every later time (with the default "
            "flat implied vol the skewed slices make the local variance "
            "negative there and the note is a 400). Dupire local vol on 252 "
            "steps per year, 2048 Sobol paths with Brownian bridge and "
            "antithetic variates. Synthetic vols; the price is not a market "
            "value. Same-stream Monte Carlo parity on every reported scalar "
            "(the reference applies the same time clamp in Python)."
        ),
        "request": "structured_note/synthetic_ndx_rty_5y_autocall_on_svi_flat_local_vol.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "worst-of", "SVI slices", "SviVolSpec",
                      "Dupire local vol", "local_vol_time_extrapolation", "steps_per_year",
                      "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_synthetic_spx_2y_autocall_svi_quoted_strike_edges",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "Two-year autocall on SPX under SVI slices fitted to 60-115 % quotes (strike_min / strike_max edges)",
        "description": (
            "A single-underlying two-year autocall (100 % call after one year, "
            "60 % European barrier) on the eight SVI slices that "
            "/calibrate-vol-surface fits to a synthetic SPX-like sheet quoted "
            "only from 60 % to 115 % of the spot (examples/data/vol_surface/"
            "synthetic_spx_steep_wings_sheet_svi.json). The raw SVI wings beyond "
            "the quotes carry butterfly arbitrage; the slices carry the quoted "
            "strike range (strike_min / strike_max) and the Dupire local vol is "
            "held at the edge beyond it, as for a grid (without the edges the "
            "note is a 400: negative local variance at 30 % of the spot inside "
            "the expiry range). Dupire local vol on 252 steps per year, 4096 "
            "Sobol paths with Brownian bridge and antithetic variates. "
            "Synthetic vols; the price is not a market value. Same-stream Monte "
            "Carlo parity on every reported scalar (the reference applies the "
            "same strike clamp in Python)."
        ),
        "request": "structured_note/synthetic_spx_2y_autocall_on_svi_quoted_strike_edges.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "single underlying", "SVI slices", "SviVolSpec",
                      "strike_min / strike_max", "Dupire local vol", "steps_per_year",
                      "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_synthetic_spx_1y_autocall_daily_expiry_svi",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "One-year autocall on SPX under calendar-consistent SVI slices fitted to daily expiries",
        "description": (
            "A single-underlying one-year autocall (100 % call after six "
            "months, 60 % European barrier) on the fifteen SVI slices that "
            "/calibrate-vol-surface returns for a synthetic SPX-like sheet with "
            "eight consecutive daily expiries, jittered at-the-money vols, 1 % "
            "noise and a minimum price, read at fixed forward moneyness between "
            "expiries (examples/data/vol_surface/"
            "synthetic_spx_daily_expiries_sheet_svi.json), next to the dividend "
            "curve /calibrate-implied-forwards returns for the same sheet. "
            "Fitted one by one the daily slices cross and the note is a 400 "
            "(decreasing variance); the calendar-consistent fit orders them "
            "and returns per-expiry local-vol strike ranges "
            "(local_vol_strike_range PerExpiry; within 2e-4 years of an "
            "expiry the two ranges around it intersected), which the "
            "reference applies in Python. Dupire local vol on 252 steps per year, 4096 Sobol "
            "paths with Brownian bridge and antithetic variates. Synthetic "
            "vols; the price is not a market value. Same-stream Monte Carlo "
            "parity on every reported scalar."
        ),
        "request": "structured_note/synthetic_spx_1y_autocall_on_daily_expiry_svi.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "single underlying", "SVI slices", "SviVolSpec",
                      "local_vol_strike_range PerExpiry", "calendar-consistent fit",
                      "Dupire local vol", "steps_per_year", "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_synthetic_spx_1y_autocall_daily_expiry_ssvi",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "One-year autocall on SPX under eSSVI slices fitted to daily expiries (closed-form local vol)",
        "description": (
            "The daily-expiry autocall of the SVI row on the fifteen eSSVI "
            "slices /calibrate-vol-surface returns with method Ssvi for the "
            "same synthetic sheet (three slices raised at the money where the "
            "jittered quotes break the calendar condition). The note simulates "
            "the closed-form eSSVI local vol (no Dupire stencil), corrected for "
            "the note's forward against the slices' reference forward, read "
            "unclamped (the payload carries no strike range) and continued "
            "beyond the last slice by the model itself. 252 steps per year, 4096 Sobol paths with "
            "Brownian bridge and antithetic variates. Synthetic vols; the price "
            "is not a market value. Same-stream Monte Carlo parity on every "
            "reported scalar (the reference evaluates the eSSVI local vol in "
            "Python)."
        ),
        "request": "structured_note/synthetic_spx_1y_autocall_on_daily_expiry_ssvi.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "single underlying", "eSSVI slices", "SsviVolSpec",
                      "closed-form local vol", "unclamped local vol",
                      "steps_per_year", "same-stream Monte Carlo parity"],
    },
    {
        "id": "structured_note_jpm_review_notes_ndx_rty_spx_46661pt64",
        "product": "structured_note",
        "family": "Structured Notes",
        "title": "JPMorgan Review Notes on the least performing of NDX/RTY/SPX (real market data, issuer value 937.30)",
        "description": (
            "A public SEC-filed five-year note (CUSIP 46661PT64) priced on "
            "primary-source market data as of its 2026-10-19 pricing date: "
            "Treasury par curve, VXN/RVX/VIX closes as flat vols, one-year "
            "historical 3x3 correlation, QQQ/IWM/SPY trailing dividend yields, no "
            "funding spread. 49 monthly 100 % review dates with a step-up call "
            "premium from 8.8 % to 44 % expressed as memory coupons, 70 % "
            "European barrier, no upside. The filing states the issuer's "
            "estimated value, 937.30 per 1,000; the engine gives 911.8 +/- 0.9 "
            "(see examples/data/structured_note/README.md)."
        ),
        "request": "structured_note/jpm_review_notes_ndx_rty_spx_46661pt64.json",
        "ql_pricer": "price_structured_note_ql",
        "tolerance": STRUCTURED_NOTE_TOLERANCE,
        "compare": "fields",
        "exercises": ["structured note", "worst-of", "three underlyings", "step-up call premium",
                      "memory coupons", "real market data", "issuer estimated value"],
    },
]
