"""ISO 3166-1 numeric country codes (loaded from iso3166_numeric.json)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

# Non-standard ISO entries used by STRIDE (not in common ISO 3166-1 JSON dumps).
STRIDE_EXTRA_IDS = (
    383,  # Kosovo (user-assigned; not in all ISO datasets)
    999,  # European Union aggregate
)

_DATA_PATH = Path(__file__).with_name("iso3166_numeric.json")


@lru_cache(maxsize=1)
def iso3166_numeric_codes() -> tuple[int, ...]:
    with _DATA_PATH.open(encoding="utf-8") as f:
        payload = json.load(f)
    return tuple(payload["numeric_codes"])


def all_candidate_ids(*, include_stride_extras: bool = True) -> list[int]:
    ids = set(iso3166_numeric_codes())
    if include_stride_extras:
        ids.update(STRIDE_EXTRA_IDS)
    return sorted(ids)
