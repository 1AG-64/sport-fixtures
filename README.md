# Festive sport fixtures, 22 December 2026 to 5 January 2027

- `scripts/build.py` fetches fixtures and writes `docs/`
- `data/tv.json` TV channels, each with a source link (edit by hand)
- `data/manual.json` events with no feed (darts final)
- `.github/workflows/refresh.yml` runs the script every 6 hours and publishes `docs/`

Setup: repository Settings > Pages > Source: **GitHub Actions**.
