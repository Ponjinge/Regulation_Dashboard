#!/usr/bin/env python3
"""
Scrape stablecoin regulation data from STRIDE tracker (tracker.stride.sc).

Uses the same public JSON APIs as the website:
  - GET /api/countries/list    — all valid country IDs on the tracker (lightest)
  - GET /api/countries/table   — country summary table rows
  - GET /api/countries/{id}    — country detail page data
  - GET /api/laws/{id}
  - GET /api/events/country/{id}
  - GET /api/issuers/country/{id}

Country IDs are ISO 3166-1 numeric codes (e.g. 250 = France, 840 = USA), plus
STRIDE-specific codes such as 999 (European Union).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from iso3166_numeric import STRIDE_EXTRA_IDS, all_candidate_ids, iso3166_numeric_codes

BASE_URL = "https://tracker.stride.sc"
ID_SOURCE_TRACKER = "tracker"
ID_SOURCE_ISO = "iso"
DEFAULT_OUTPUT = Path("data")

STAGE_LABELS = {
    3: "Live",
    2: "Proposed",
    1: "Draft",
    0: "No Framework/Banned",
}

PERMIT_LABELS = {
    0: "Prohibited",
    1: "Allowed",
    2: "Unspecified",
}


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": "RegulationDashboardScraper/1.0 (+research; respects public API)",
            "Accept": "application/json",
        }
    )
    return s


def _get_json(session: requests.Session, path: str) -> Any | None:
    url = f"{BASE_URL}{path}"
    try:
        r = session.get(url, timeout=60)
    except requests.RequestException as exc:
        return {"_error": str(exc), "_url": url}

    if r.status_code == 404:
        return None
    if not r.ok:
        return {"_error": f"HTTP {r.status_code}", "_url": url, "_body": r.text[:500]}

    try:
        return r.json()
    except json.JSONDecodeError:
        return {"_error": "invalid JSON", "_url": url, "_body": r.text[:500]}


def enrich_table_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    stage = row.get("stage")
    out["stage_label"] = STAGE_LABELS.get(stage, "Unknown")
    for key in ("fiat_backed", "crypto_backed", "commodity_backed", "algorithm_backed"):
        if key in row:
            out[f"{key}_label"] = PERMIT_LABELS.get(row[key], "Unknown")
    return out


def fetch_countries_table(session: requests.Session) -> list[dict[str, Any]]:
    payload = _get_json(session, "/api/countries/table")
    if not payload or not isinstance(payload, dict):
        raise RuntimeError(f"Failed to load countries table: {payload}")
    rows = payload.get("data") or []
    return [enrich_table_row(r) for r in rows]


def fetch_tracker_country_ids(session: requests.Session) -> list[int]:
    """IDs known to exist on STRIDE — one lightweight request, no 404 probing."""
    payload = _get_json(session, "/api/countries/list")
    if not isinstance(payload, list):
        raise RuntimeError(f"Failed to load countries list: {payload}")
    return sorted(int(row["id"]) for row in payload if "id" in row)


def resolve_country_ids(session: requests.Session, id_source: str) -> tuple[list[int], str]:
    if id_source == ID_SOURCE_TRACKER:
        ids = fetch_tracker_country_ids(session)
        note = "IDs from GET /api/countries/list (authoritative, no wasted requests)"
    elif id_source == ID_SOURCE_ISO:
        ids = all_candidate_ids(include_stride_extras=True)
        note = (
            f"IDs from ISO 3166-1 numeric codes ({len(iso3166_numeric_codes())} codes) "
            f"+ STRIDE extras {list(STRIDE_EXTRA_IDS)}; may include 404s for unlisted countries"
        )
    else:
        raise ValueError(f"Unknown id_source: {id_source}")

    return ids, note


def fetch_country_bundle(session: requests.Session, country_id: int) -> dict[str, Any] | None:
    detail = _get_json(session, f"/api/countries/{country_id}")
    if detail is None:
        return None
    if isinstance(detail, dict) and detail.get("error"):
        return None

    stage = detail.get("stage")
    detail["stage_label"] = STAGE_LABELS.get(stage, "Unknown")
    for key in ("fiat_backed", "crypto_backed", "commodity_backed", "algorithm_backed"):
        if key in detail:
            detail[f"{key}_label"] = PERMIT_LABELS.get(detail[key], "Unknown")

    laws = _get_json(session, f"/api/laws/{country_id}")
    events = _get_json(session, f"/api/events/country/{country_id}")
    issuers = _get_json(session, f"/api/issuers/country/{country_id}")

    return {
        "id": country_id,
        "url": f"{BASE_URL}/country.html?id={country_id}",
        "detail": detail,
        "laws": laws if isinstance(laws, list) else [],
        "events": events if isinstance(events, list) else [],
        "issuers": issuers if isinstance(issuers, list) else [],
    }


def scrape(
    output_dir: Path,
    id_source: str = ID_SOURCE_TRACKER,
    workers: int = 8,
    delay: float = 0.05,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    session = _session()

    print("Fetching countries table…", file=sys.stderr)
    table_rows = fetch_countries_table(session)
    print(f"  {len(table_rows)} countries in table", file=sys.stderr)

    ids, id_note = resolve_country_ids(session, id_source)
    print(f"ID source: {id_source} — {len(ids)} IDs", file=sys.stderr)
    print(f"  {id_note}", file=sys.stderr)
    print(f"Fetching details for {len(ids)} IDs (workers={workers})…", file=sys.stderr)

    countries: list[dict[str, Any]] = []
    not_found: list[int] = []
    errors: list[dict[str, Any]] = []

    def work(cid: int) -> tuple[int, dict[str, Any] | None]:
        # Fresh session per thread is safer for requests
        bundle = fetch_country_bundle(_session(), cid)
        if delay:
            time.sleep(delay)
        return cid, bundle

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, cid): cid for cid in ids}
        done = 0
        for fut in as_completed(futures):
            cid, bundle = fut.result()
            done += 1
            if done % 50 == 0 or done == len(ids):
                print(f"  progress {done}/{len(ids)}", file=sys.stderr)
            if bundle is None:
                not_found.append(cid)
            elif bundle.get("detail", {}).get("_error"):
                errors.append({"id": cid, "detail": bundle["detail"]})
            else:
                countries.append(bundle)

    countries.sort(key=lambda c: c["id"])
    table_by_id = {int(r["id"]): r for r in table_rows}

    manifest = {
        "source": BASE_URL,
        "scraped_at": datetime.now(timezone.utc).isoformat(),
        "api_endpoints": {
            "table": f"{BASE_URL}/api/countries/table",
            "country": f"{BASE_URL}/api/countries/{{id}}",
            "laws": f"{BASE_URL}/api/laws/{{id}}",
            "events": f"{BASE_URL}/api/events/country/{{id}}",
            "issuers": f"{BASE_URL}/api/issuers/country/{{id}}",
        },
        "id_source": id_source,
        "id_resolution": id_note,
        "id_note": "Country IDs are ISO 3166-1 numeric codes (e.g. 250=France, 840=United States).",
        "counts": {
            "table_rows": len(table_rows),
            "ids_requested": len(ids),
            "countries_with_detail": len(countries),
            "ids_not_found": len(not_found),
            "errors": len(errors),
        },
        "stage_labels": STAGE_LABELS,
        "permit_labels": PERMIT_LABELS,
    }

    table_path = output_dir / "countries_table.json"
    full_path = output_dir / "countries_full.json"
    manifest_path = output_dir / "manifest.json"

    table_payload = {"manifest": manifest, "countries": table_rows}
    full_payload = {
        "manifest": manifest,
        "countries_table": table_rows,
        "countries": countries,
        "ids_not_found": not_found,
        "errors": errors,
    }

    table_path.write_text(json.dumps(table_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    full_path.write_text(json.dumps(full_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    per_country_dir = output_dir / "countries"
    per_country_dir.mkdir(exist_ok=True)
    for c in countries:
        cid = c["id"]
        row = table_by_id.get(cid)
        out = {"table_summary": row, **c} if row else c
        (per_country_dir / f"{cid}.json").write_text(
            json.dumps(out, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    print(file=sys.stderr)
    print(f"Wrote {table_path}", file=sys.stderr)
    print(f"Wrote {full_path}", file=sys.stderr)
    print(f"Wrote {len(countries)} files under {per_country_dir}/", file=sys.stderr)

    return manifest


def main() -> None:
    p = argparse.ArgumentParser(description="Scrape STRIDE stablecoin regulation tracker.")
    p.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT, help="Output directory")
    p.add_argument(
        "--id-source",
        choices=(ID_SOURCE_TRACKER, ID_SOURCE_ISO),
        default=ID_SOURCE_TRACKER,
        help=(
            "How to choose country IDs: 'tracker' uses /api/countries/list (default, "
            "~203 IDs, fastest). 'iso' uses all ISO 3166-1 numeric codes (~249) plus "
            "STRIDE extras — useful to discover new entries, with some 404s."
        ),
    )
    p.add_argument("--workers", type=int, default=8, help="Parallel workers (default: 8)")
    p.add_argument("--delay", type=float, default=0.05, help="Delay seconds between requests per worker")
    args = p.parse_args()

    manifest = scrape(
        output_dir=args.output,
        id_source=args.id_source,
        workers=args.workers,
        delay=args.delay,
    )
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
