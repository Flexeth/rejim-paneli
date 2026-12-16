# debidelta v3 — site files

This package implements the v3 product and information architecture.

## What changed
- `/` and `/en/` are bilingual landing pages explaining the product proposition.
- The live dashboard moved to `#/panel`.
- Navigation: Panel / Probabilities / Ledger / Research Lab.
- The panel first shows today's liquidity reading and 90-day probability.
- Positioning details and the indicator library are collapsed by default.
- The Probabilities page focuses on the 90-day forecast and skill label; 30 days is secondary.
- Brier/RPS, calibration, model diagnostics and source quality remain in Research Lab.
- The homepage proof strip reads live values from `data/data.json`.

## Data contract
The frontend reads the existing `data/data.json` and existing fields including `updated`, `series`, `forecast`, `backtest`, `ledger`, `ledger_summary`, `summary`, `meta`, `meta_en`, `parts`, `z`, `liq_stats`, `pos_pct`, `model`, `errors`, and `explain`.

No mock data is included. Missing fields render as unavailable/empty states; the frontend does not manufacture forecasts or ledger outcomes.

## Install
Merge this package's `site/` contents into the existing repository's `site/` directory. Preserve all existing files under `site/data/` (including `data/data.json`, ledger JSON files and timestamp proofs), `site/assets/` (official logo and favicon files), `scripts/`, and `.github/`.

The package intentionally does not include `site/data/` or overwrite official assets. It adds no new folders beyond the existing `site/en/` and `site/i18n/` directories. File names remain `index.html`, `app.js`, `styles.css`, and the existing translation JSON files. No backend, new data source, model, payment, or membership system is added.
