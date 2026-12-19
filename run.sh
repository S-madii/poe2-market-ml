#!/usr/bin/env bash
cd /home/reyushi/repos/poe2-market-ml || exit 1
exec env PYTHONPATH=/home/reyushi/repos/poe2-market-ml/src /home/reyushi/repos/poe2-market-ml/.venv/bin/python -m poe2_market_ml.main "$@"
