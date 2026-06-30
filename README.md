# Regulation Dashboard

Scrapers for global stablecoin regulation and US digital-asset legislation data.

## Sources

- [STRIDE Stablecoin Regulation Tracker](https://tracker.stride.sc) — 200+ countries
- [Bitcoin Laws](https://www.bitcoinlaws.io) — US state & federal bills (Legiscan)

## Setup

```bash
python3 -m pip install -r requirements.txt
```

## Scrape global regulation (STRIDE)

```bash
python3 scrape_stride.py
```

Writes to `data/` — countries table, full detail, and per-country JSON files.

Use `--id-source tracker` (default) for the fastest run, or `--id-source iso` to probe ISO 3166-1 numeric codes.

## Scrape US legislation (Bitcoin Laws)

```bash
python3 scrape_bitcoinlaws.py
```

Writes to `data/us/` — bills table, full detail, categories, and per-bill JSON files.

## Output layout

```
data/
├── countries_table.json
├── countries_full.json
├── countries/{id}.json
├── manifest.json
└── us/
    ├── bills_table.json
    ├── bills_full.json
    ├── categories.json
    └── bills/{legiscan_id}.json
```

## Disclaimer

Data is scraped from third-party sources for research purposes. Verify with official sources before relying on it for legal or compliance decisions.
