"""Market data placeholders in Quantra requests, resolved on the client side.

A request is written as usual, and where market data would go the user
writes a placeholder: a JSON object with exactly one key `$<source>` whose
value is the source's parameters (a JSON object):

    {"curves": [{"contract": {"$databento": {"product": "CL"}},
                 "interpolation": "Linear"}],
     "pricing": {"as_of_date": "2026-11-13"}}

`resolve_request` replaces every placeholder with the value its source
provides and returns an ordinary request; the engine never sees a
placeholder, a vendor or a key. A request with no placeholder comes back
unchanged (a copy). A result that still holds a `$` key is never returned.

What a placeholder may stand for is fixed by its position (POSITIONS); in
this version a commodity futures contract:

    pricing.commodity.contracts[i]                a finished contract (/price-commodity-swap):
                                                  KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE
    curves[i].contract                            a contract being built (/build-commodity-curves)
    pricing.commodity.curve_builds[i].contract    a contract being built (/price-commodity-swap):
                                                  KIND_COMMODITY_FUTURES_CONTRACT

Anywhere else it is refused with its path. The object around the
placeholder (for a build: `interpolation`, `extrapolate_flat`, ...) is
passed to the source, which applies its own rules against it.

Adding a source = an object implementing `Source` (a name, the kinds it
provides, `provide`) passed in the `sources` mapping; nothing here changes.
This module is vendor-neutral: it imports no source.

Python 3.9+ standard library only.
"""

from __future__ import annotations

import copy
import dataclasses
import re
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

KIND_COMMODITY_FUTURES_CONTRACT = "commodity_futures_contract"
KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE = "commodity_futures_contract_complete"

ANY_INDEX = int
# (path pattern, kind): a pattern element is a key or ANY_INDEX (any list index)
POSITIONS = (
    # a finished contract: every live month must come with a price
    (("pricing", "commodity", "contracts", ANY_INDEX), KIND_COMMODITY_FUTURES_CONTRACT_COMPLETE),
    # a contract being built: months without a price are filled by the engine
    (("curves", ANY_INDEX, "contract"), KIND_COMMODITY_FUTURES_CONTRACT),
    (("pricing", "commodity", "curve_builds", ANY_INDEX, "contract"), KIND_COMMODITY_FUTURES_CONTRACT),
)


class PlaceholderError(ValueError):
    """A refusal of the resolver. `reason`: UnknownSource, BadPlaceholder,
    BadPosition, SourceRefused, Unresolved; `path` names the place in the
    request (None when it is about the whole request)."""

    def __init__(self, reason: str, message: str, path: Optional[str] = None):
        super().__init__(message)
        self.reason = reason
        self.path = path


class SourceRefusal(ValueError):
    """What a source raises when it cannot provide a value; `reason` is the
    source's own code (for Databento: NoData, NeedsInterpolation, ...)."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclasses.dataclass(frozen=True)
class ProvideContext:
    """What a source is told about the placeholder it fills."""
    path: str                       # e.g. "curves[0].contract"
    kind: str                       # what is expected there, e.g. KIND_COMMODITY_FUTURES_CONTRACT
    as_of_date: Optional[str]       # the request's pricing.as_of_date (or the caller's override)
    container: Mapping[str, Any]    # a copy of the object holding the placeholder (e.g. the curve
                                    # build), without it; {} when the placeholder is a list element


@dataclasses.dataclass
class Provided:
    value: Any                      # the JSON value that replaces the placeholder
    report: dict                    # what was filled and from what (no prices by default)


@runtime_checkable
class Source(Protocol):
    """A market data source.

    name   the placeholder key without `$` ("databento" for `$databento`).
    kinds  the kinds of value it can provide (KIND_* constants).
    provide(kind, params, context) -> Provided, or raise SourceRefusal.

    Optional: estimate_cost(kind, params, context) -> (key, usd); placeholders
    returning the same key are counted once."""

    name: str
    kinds: frozenset

    def provide(self, kind: str, params: dict, context: ProvideContext) -> Provided: ...


@dataclasses.dataclass
class Placeholder:
    tokens: tuple
    path: str
    source: str
    params: dict
    kind: Optional[str] = None
    container: Optional[dict] = None


@dataclasses.dataclass
class ResolvedRequest:
    request: dict
    report: dict


def render_path(tokens) -> str:
    out = ""
    for t in tokens:
        if isinstance(t, int):
            out += f"[{t}]"
        else:
            out += ("." if out else "") + str(t)
    return out or "<request>"


def _is_placeholder_candidate(obj) -> bool:
    return isinstance(obj, dict) and any(isinstance(k, str) and k.startswith("$") for k in obj)


def find_placeholders(request) -> list:
    """Every placeholder of the request, in document order (parameters are not searched)."""
    found = []

    def walk(obj, tokens):
        if isinstance(obj, dict):
            if _is_placeholder_candidate(obj):
                path = render_path(tokens)
                if len(obj) != 1:
                    raise PlaceholderError(
                        "BadPlaceholder",
                        f"{path}: a placeholder is an object with exactly one key `$<source>`; "
                        f"found keys {sorted(obj)}", path)
                (key, params), = obj.items()
                name = key[1:]
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
                    raise PlaceholderError("BadPlaceholder", f"{path}: bad source name {key!r}", path)
                if not isinstance(params, dict):
                    raise PlaceholderError(
                        "BadPlaceholder", f"{path}: the parameters of {key} must be a JSON object", path)
                found.append(Placeholder(tuple(tokens), path, name, params))
                return
            for k, v in obj.items():
                walk(v, tokens + [k])
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                walk(v, tokens + [i])

    walk(request, [])
    return found


def kind_at(tokens) -> Optional[str]:
    for pattern, kind in POSITIONS:
        if len(pattern) == len(tokens) and all(
                (p is ANY_INDEX and isinstance(t, int)) or p == t for p, t in zip(pattern, tokens)):
            return kind
    return None


def _get(obj, tokens):
    for t in tokens:
        obj = obj[t]
    return obj


def _plan(request, sources: Mapping[str, Source]) -> list:
    """The placeholders, checked (source known, position allowed), before any source is called."""
    if not isinstance(request, dict):
        raise PlaceholderError("BadPlaceholder", "a request is a JSON object")
    placeholders = find_placeholders(request)
    for ph in placeholders:
        if ph.source not in sources:
            raise PlaceholderError(
                "UnknownSource",
                f"{ph.path}: unknown source '{ph.source}'; known: "
                f"{', '.join(sorted(sources)) or 'none'}", ph.path)
        kind = kind_at(ph.tokens)
        if kind is None or kind not in sources[ph.source].kinds:
            raise PlaceholderError(
                "BadPosition", f"source '{ph.source}' cannot provide a value at {ph.path}", ph.path)
        ph.kind = kind
        container = _get(request, ph.tokens[:-1])
        ph.container = ({k: copy.deepcopy(v) for k, v in container.items() if k != ph.tokens[-1]}
                        if isinstance(container, dict) else {})
    return placeholders


def _as_of(request, as_of_date):
    if as_of_date is not None:
        return as_of_date
    pricing = request.get("pricing")
    if isinstance(pricing, dict) and isinstance(pricing.get("as_of_date"), str):
        return pricing["as_of_date"]
    return None


def _context(ph, as_of):
    return ProvideContext(path=ph.path, kind=ph.kind, as_of_date=as_of, container=ph.container)


def resolve_request(request: dict, sources: Mapping[str, Source], *,
                    as_of_date: Optional[str] = None) -> ResolvedRequest:
    """Replace every placeholder by the value of its source.

    `sources` maps a source name to a Source; `as_of_date` overrides the
    request's `pricing.as_of_date` as the default date given to sources.
    Returns ResolvedRequest(request, report): the filled request (a new
    object; the input is not modified) and {"placeholders": [{path, source,
    kind, params, ...the source's report}]}. Raises PlaceholderError."""
    placeholders = _plan(request, sources)
    out = copy.deepcopy(request)
    as_of = _as_of(request, as_of_date)
    entries = []
    for ph in placeholders:
        source = sources[ph.source]
        try:
            provided = source.provide(ph.kind, copy.deepcopy(ph.params), _context(ph, as_of))
        except SourceRefusal as e:
            raise PlaceholderError(
                "SourceRefused", f"{ph.path}: source '{ph.source}' refused [{e.reason}]: {e}",
                ph.path) from None
        if _has_dollar_key(provided.value):
            raise PlaceholderError(
                "Unresolved", f"{ph.path}: source '{ph.source}' returned a value with a `$` key",
                ph.path)
        parent = _get(out, ph.tokens[:-1])
        parent[ph.tokens[-1]] = provided.value
        entries.append({"path": ph.path, "source": ph.source, "kind": ph.kind,
                        "params": copy.deepcopy(ph.params), **provided.report})
    if _has_dollar_key(out):
        raise PlaceholderError("Unresolved", "the resolved request still holds a `$` key")
    return ResolvedRequest(request=out, report={"placeholders": entries})


def estimate_request_cost(request: dict, sources: Mapping[str, Source], *,
                          as_of_date: Optional[str] = None) -> dict:
    """{"placeholders": [{path, source, key, usd}], "total": usd} from each
    source's estimate_cost; a key seen twice is counted once. A source
    without estimate_cost is listed with usd None."""
    placeholders = _plan(request, sources)
    as_of = _as_of(request, as_of_date)
    rows, seen, total = [], set(), 0.0
    for ph in placeholders:
        source = sources[ph.source]
        estimate = getattr(source, "estimate_cost", None)
        if estimate is None:
            rows.append({"path": ph.path, "source": ph.source, "key": None, "usd": None})
            continue
        try:
            key, usd = estimate(ph.kind, copy.deepcopy(ph.params), _context(ph, as_of))
        except SourceRefusal as e:
            raise PlaceholderError(
                "SourceRefused", f"{ph.path}: source '{ph.source}' refused [{e.reason}]: {e}",
                ph.path) from None
        counted = (ph.source, key) not in seen
        seen.add((ph.source, key))
        if counted:
            total += usd
        rows.append({"path": ph.path, "source": ph.source, "key": key, "usd": usd,
                     "counted": counted})
    return {"placeholders": rows, "total": total}


def _has_dollar_key(obj) -> bool:
    if isinstance(obj, dict):
        return any(isinstance(k, str) and k.startswith("$") for k in obj) or any(
            _has_dollar_key(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_dollar_key(v) for v in obj)
    return False
