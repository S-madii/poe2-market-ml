# Contributing to PoE 2 Market & Farm Advisor

Contributions, bug reports, and feature PRs are welcome!

## Development Setup

```bash
git clone https://github.com/S-madii/poe2-market-ml.git
cd poe2-market-ml
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Run the app:
```bash
./run.sh
```

Run tests:
```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Pull Request Guidelines
- Keep modules focused under `src/poe2_market_ml/` (`data/`, `domain/`, `platform/`, `ui/`).
- Add or update unit tests in `tests/` for any domain logic changes.
- Respect `poe.ninja` rate limits (keep caching intact; never add tight polling loops).
- Never commit `.venv/`, `market_history.db*`, or `cache/`.
