#!/usr/bin/env python3
"""
Scrape US digital-asset legislation from Bitcoin Laws (bitcoinlaws.io).

Data is embedded in the Next.js RSC (React Server Components) flight payload on
each page — there is no separate public JSON API. This script downloads the HTML
and extracts the bills array (Legiscan-sourced metadata, topics, sponsors, etc.).

Sources:
  - https://www.bitcoinlaws.io           — all tracked bills (~333)
  - https://www.bitcoinlaws.io/reserve-race — strategic reserve bills subset
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

BASE_URL = "https://www.bitcoinlaws.io"
DEFAULT_OUTPUT = Path("data/us")

RSC_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,"((?:\\.|[^"\\])*)"\]\)')


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": "RegulationDashboardScraper/1.0 (+research)",
            "Accept": "text/html,application/xhtml+xml",
        }
    )
    return s


def sanitize(value: Any) -> Any:
    """Replace Next.js RSC sentinel values with JSON-safe nulls."""
    if value == "$undefined":
        return None
    if isinstance(value, dict):
        return {k: sanitize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


def _extract_bills_object(html: str) -> dict[str, Any] | None:
    chunks = RSC_PUSH_RE.findall(html)
    bills_chunks = [c for c in chunks if "legiscan_id" in c]
    if not bills_chunks:
        return None

    text = json.loads(f'"{bills_chunks[0]}"')
    marker = '"bills":'
    idx = text.find(marker)
    if idx == -1:
        return None

    brace = text.rfind("{", 0, idx)
    sub = text[brace:]
    depth = 0
    in_str = False
    esc = False

    for i, ch in enumerate(sub):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(sub[: i + 1])
    return None


def fetch_page_payload(session: requests.Session, path: str) -> dict[str, Any]:
    url = f"{BASE_URL}{path}"
    r = session.get(url, timeout=120)
    r.raise_for_status()
    payload = _extract_bills_object(r.text)
    if payload is None:
        raise RuntimeError(f"No bills payload found in {url}")
    return sanitize(payload)


def enrich_bill(bill: dict[str, Any]) -> dict[str, Any]:
    out = dict(bill)
    out["category_names"] = [c["name"] for c in bill.get("categories") or [] if isinstance(c, dict)]
    out["category_slugs"] = [c["slug"] for c in bill.get("categories") or [] if isinstance(c, dict)]
    sponsors = bill.get("sponsors") or []
    out["primary_sponsor"] = next(
        (s.get("name") for s in sponsors if isinstance(s, dict) and s.get("is_primary")),
        sponsors[0].get("name") if sponsors and isinstance(sponsors[0], dict) else None,
    )
    out["sponsor_names"] = [s.get("name") for s in sponsors if isinstance(s, dict) and s.get("name")]
    return out


def summarize_bills(bills: list[dict[str, Any]]) -> dict[str, Any]:
    by_state: dict[str, int] = {}
    by_stage: dict[str, int] = {}
    by_party: dict[str, int] = {}
    active = enacted = dead = 0

    for b in bills:
        state = b.get("state") or "?"
        by_state[state] = by_state.get(state, 0) + 1
        stage = b.get("stage") or "Unknown"
        by_stage[stage] = by_stage.get(stage, 0) + 1
        party = b.get("party") or "?"
        by_party[party] = by_party.get(party, 0) + 1
        if b.get("is_dead"):
            dead += 1
        elif b.get("stage") == "Enacted":
            enacted += 1
        else:
            active += 1

    return {
        "total": len(bills),
        "active": active,
        "enacted": enacted,
        "dead": dead,
        "by_state": dict(sorted(by_state.items())),
        "by_stage": dict(sorted(by_stage.items(), key=lambda x: (-x[1], x[0]))),
        "by_party": dict(sorted(by_party.items())),
    }


def scrape(output_dir: Path, include_reserve_race: bool) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    session = _session()

    print("Fetching main bill list…", file=sys.stderr)
    main = fetch_page_payload(session, "/")
    bills = [enrich_bill(b) for b in main.get("bills") or []]
    categories = main.get("categories") or []
    print(f"  {len(bills)} bills, {len(categories)} topic categories", file=sys.stderr)

    reserve_bills: list[dict[str, Any]] = []
    if include_reserve_race:
        print("Fetching reserve-race page…", file=sys.stderr)
        reserve = fetch_page_payload(session, "/reserve-race")
        reserve_bills = [enrich_bill(b) for b in reserve.get("bills") or []]
        print(f"  {len(reserve_bills)} reserve bills", file=sys.stderr)

    scraped_at = datetime.now(timezone.utc).isoformat()
    summary = summarize_bills(bills)

    manifest = {
        "source": BASE_URL,
        "data_provider": "Legiscan (via Bitcoin Laws)",
        "scraped_at": scraped_at,
        "pages": {
            "main": f"{BASE_URL}/",
            "reserve_race": f"{BASE_URL}/reserve-race" if include_reserve_race else None,
        },
        "extraction": "Next.js RSC flight payload (self.__next_f.push) embedded in HTML",
        "summary": summary,
        "counts": {
            "bills": len(bills),
            "categories": len(categories),
            "reserve_race_bills": len(reserve_bills),
        },
    }

    table_rows = [
        {
            "id": b.get("id"),
            "legiscan_id": b.get("legiscan_id"),
            "state": b.get("state"),
            "bill_number": b.get("bill_number"),
            "title": b.get("title"),
            "stage": b.get("stage"),
            "party": b.get("party"),
            "is_dead": b.get("is_dead"),
            "is_reserve_bill": b.get("is_reserve_bill"),
            "last_action_date": b.get("last_action_date"),
            "category_names": b.get("category_names"),
            "legiscan_url": b.get("legiscan_url"),
            "state_link": b.get("state_link"),
        }
        for b in bills
    ]

    bills_path = output_dir / "bills_full.json"
    table_path = output_dir / "bills_table.json"
    categories_path = output_dir / "categories.json"
    manifest_path = output_dir / "manifest.json"

    full_payload = {
        "manifest": manifest,
        "categories": categories,
        "bills": bills,
        "reserve_race_bills": reserve_bills if include_reserve_race else None,
    }
    table_payload = {"manifest": manifest, "bills": table_rows}

    bills_path.write_text(json.dumps(full_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    table_path.write_text(json.dumps(table_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    categories_path.write_text(
        json.dumps({"manifest": manifest, "categories": categories}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    per_bill_dir = output_dir / "bills"
    per_bill_dir.mkdir(exist_ok=True)
    for b in bills:
        leg_id = b.get("legiscan_id")
        if leg_id is None:
            continue
        (per_bill_dir / f"{leg_id}.json").write_text(
            json.dumps(b, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    print(file=sys.stderr)
    print(f"Wrote {bills_path}", file=sys.stderr)
    print(f"Wrote {table_path}", file=sys.stderr)
    print(f"Wrote {len(bills)} files under {per_bill_dir}/", file=sys.stderr)

    return manifest


def main() -> None:
    p = argparse.ArgumentParser(description="Scrape US legislation from bitcoinlaws.io")
    p.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT, help="Output directory")
    p.add_argument(
        "--include-reserve-race",
        action="store_true",
        help="Also scrape /reserve-race (subset; usually already in main list)",
    )
    args = p.parse_args()

    manifest = scrape(args.output, include_reserve_race=args.include_reserve_race)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
