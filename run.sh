#!/usr/bin/env bash
cd /home/reyushi/repos/poe2-market-ml || exit 1
exec /home/reyushi/repos/poe2-market-ml/.venv/bin/python /home/reyushi/repos/poe2-market-ml/app.py "$@"
