"""Minimal client for SCB:s PxWebApi 2.0 and a json-stat2 parser.

Only the standard library is used. Values are parsed as ``Decimal`` so that
SCB:s published rounding (one or two decimals) is kept exactly.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from decimal import Decimal
from itertools import product
from typing import Callable, Iterator, Mapping, Sequence

BASE_URL = "https://statistikdatabasen.scb.se/api/v2"
USER_AGENT = "riksbanksanalys/0.1 (+https://www.scb.se/api)"


class SCBError(RuntimeError):
    pass


@dataclass(frozen=True)
class Cell:
    """One json-stat2 cell, keyed by dimension code -> category code."""

    coords: Mapping[str, str]
    value: Decimal | None
    status: str | None


@dataclass(frozen=True)
class Dataset:
    table_id: str
    label: str
    updated: str  # SCB:s timestamp for the table version, ISO 8601 UTC
    official: bool | None
    dimensions: Mapping[str, Mapping[str, str]]  # dim -> {code: label}
    units: Mapping[str, Mapping[str, object]]  # content code -> {"base", "decimals"}
    cells: Sequence[Cell]


def parse_jsonstat2(raw: bytes | str) -> Dataset:
    doc = json.loads(raw, parse_float=Decimal, parse_int=Decimal)
    if doc.get("class") != "dataset" or doc.get("version") != "2.0":
        raise SCBError("Svaret är inte ett json-stat2-dataset")
    ids, sizes = doc["id"], [int(s) for s in doc["size"]]
    dims: dict[str, list[str]] = {}
    labels: dict[str, dict[str, str]] = {}
    for dim, n in zip(ids, sizes):
        cat = doc["dimension"][dim]["category"]
        order = sorted(cat["index"], key=lambda k: int(cat["index"][k]))
        if len(order) != n:
            raise SCBError(f"Dimension {dim}: {len(order)} kategorier men size={n}")
        dims[dim] = order
        labels[dim] = {k: cat.get("label", {}).get(k, k) for k in order}
    values = doc["value"]
    total = 1
    for n in sizes:
        total *= n
    if isinstance(values, dict):  # sparse form
        values = [values.get(str(i)) for i in range(total)]
    if len(values) != total:
        raise SCBError(f"{len(values)} värden men förväntade {total}")
    status = doc.get("status") or {}
    if isinstance(status, list):
        status = {str(i): s for i, s in enumerate(status) if s}
    cells = [
        Cell(dict(zip(ids, combo)), values[i], status.get(str(i)))
        for i, combo in enumerate(product(*(dims[d] for d in ids)))
    ]
    px = (doc.get("extension") or {}).get("px") or {}
    units = {}
    if "ContentsCode" in doc["dimension"]:
        units = {k: {"base": u.get("base"), "decimals": int(u["decimals"]) if u.get("decimals") is not None else None}
                 for k, u in (doc["dimension"]["ContentsCode"]["category"].get("unit") or {}).items()}
    return Dataset(
        table_id=px.get("tableid", ""),
        label=doc.get("label", ""),
        updated=doc.get("updated", ""),
        official=px.get("official-statistics"),
        dimensions=labels,
        units=units,
        cells=cells,
    )


Fetcher = Callable[[str], bytes]


def http_get(url: str, *, timeout: float = 30, attempts: int = 3, sleep=time.sleep) -> bytes:
    """GET with a few retries on 429/5xx, honouring Retry-After (max 30 s)."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == attempts:
                raise SCBError(f"SCB svarade HTTP {exc.code} för {url}") from None
            delay = float(exc.headers.get("Retry-After") or 2 ** attempt)
        except urllib.error.URLError as exc:
            if attempt == attempts:
                raise SCBError(f"Kunde inte nå SCB: {exc.reason}") from None
            delay = 2 ** attempt
        sleep(min(delay, 30))
    raise AssertionError("unreachable")


def data_url(table_id: str, selection: Mapping[str, str | Sequence[str]], *, lang: str = "sv",
             base_url: str = BASE_URL) -> str:
    params: list[tuple[str, str]] = [("lang", lang), ("outputFormat", "json-stat2")]
    for dim, codes in selection.items():
        params.append((f"valueCodes[{dim}]", codes if isinstance(codes, str) else ",".join(codes)))
    return f"{base_url}/tables/{table_id}/data?{urllib.parse.urlencode(params)}"


def fetch_table(table_id: str, selection: Mapping[str, str | Sequence[str]], *,
                fetcher: Fetcher = http_get, lang: str = "sv") -> tuple[Dataset, bytes]:
    raw = fetcher(data_url(table_id, selection, lang=lang))
    ds = parse_jsonstat2(raw)
    if ds.table_id and ds.table_id != table_id:
        raise SCBError(f"Bad om {table_id} men fick {ds.table_id}")
    return ds, raw


def iter_cells(ds: Dataset) -> Iterator[Cell]:
    return iter(ds.cells)
