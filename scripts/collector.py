"""
Background price collector.

  python collector.py                 # one snapshot + watchlist alerts (used by the timer)
  python collector.py --install       # install & start hourly systemd --user timer
  python collector.py --uninstall     # stop & remove the timer
  python collector.py --status        # show timer status
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "src"))

from poe2_market_ml.data.storage import APP_DIR

UNIT = "poe2-market-collector"
UNIT_DIR = Path.home() / ".config" / "systemd" / "user"


def collect(league: str) -> int:
    from poe2_market_ml.config import setup_logging
    from poe2_market_ml.data.fetcher import PoeNinjaFetcher
    from poe2_market_ml.domain.planner import check_watchlist
    from poe2_market_ml.data.storage import MarketDatabase

    setup_logging()
    db = MarketDatabase()
    db.prune_snapshots()
    data = PoeNinjaFetcher(db).fetch_all(league, force_refresh=True)
    print(f"Fetched {len(data.items)} items (network={data.from_network}) errors={data.errors}")
    for alert in check_watchlist(db, league, data.by_id):
        print("ALERT:", alert.message)
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", "-a", "PoE 2 Market", alert.title, alert.message], check=False)
    return 0 if data.items else 1


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, check=False)


def install(league: str) -> str:
    # Allowlist-validate the league name: it ends up in a systemd ExecStart
    # line, so only plain league-name characters are allowed (REVIEW M12).
    from poe2_market_ml.config import validate_league

    try:
        safe_league = validate_league(league)
    except ValueError as exc:
        return f"Install failed: {exc}"
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    py = Path(sys.executable)
    (UNIT_DIR / f"{UNIT}.service").write_text(
        "[Unit]\nDescription=PoE 2 market price snapshot (poe.ninja)\n"
        "After=network-online.target\n\n[Service]\nType=oneshot\n"
        f"WorkingDirectory={APP_DIR}\n"
        f'ExecStart={py} {APP_DIR / "scripts" / "collector.py"} --league "{safe_league}"\n'
    )
    (UNIT_DIR / f"{UNIT}.timer").write_text(
        "[Unit]\nDescription=Hourly PoE 2 market snapshot\n\n[Timer]\n"
        "OnCalendar=hourly\nRandomizedDelaySec=300\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    _systemctl("daemon-reload")
    r = _systemctl("enable", "--now", f"{UNIT}.timer")
    return "Installed hourly collector" if r.returncode == 0 else f"Install failed: {r.stderr.strip()}"


def uninstall() -> str:
    _systemctl("disable", "--now", f"{UNIT}.timer")
    for suffix in ("service", "timer"):
        (UNIT_DIR / f"{UNIT}.{suffix}").unlink(missing_ok=True)
    _systemctl("daemon-reload")
    return "Collector removed"


def status() -> str:
    if not (UNIT_DIR / f"{UNIT}.timer").exists():
        return "Not installed"
    active = _systemctl("is-active", f"{UNIT}.timer").stdout.strip()
    nxt = _systemctl("list-timers", f"{UNIT}.timer", "--no-legend").stdout.strip()
    next_run = " ".join(nxt.split()[:3]) if nxt else "?"
    return f"{active} - next run {next_run}"


if __name__ == "__main__":
    from poe2_market_ml.data.fetcher import DEFAULT_LEAGUE

    ap = argparse.ArgumentParser()
    ap.add_argument("--league", default=DEFAULT_LEAGUE)
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.install:
        print(install(a.league))
    elif a.uninstall:
        print(uninstall())
    elif a.status:
        print(status())
    else:
        sys.exit(collect(a.league))
