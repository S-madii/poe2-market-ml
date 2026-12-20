"""0.7.2 fixes: Market Map tile click selects the item, spin-box
arrows are styled with real images, and a connect failure retries
over forced IPv4 with the real exception detail in the log."""
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data.fetcher import EXCHANGE_CATEGORIES, MarketData, MarketItem, PoeNinjaFetcher
from poe2_market_ml.data.storage import MarketDatabase
from poe2_market_ml.ui.theme import THEME


def _payload(category: str) -> dict:
    if category == "Currency":
        return {
            "items": [{"id": "exalted", "name": "Exalted Orb"}, {"id": "chaos", "name": "Chaos Orb"},
                      {"id": "divine", "name": "Divine Orb"}],
            "lines": [
                {"id": "exalted", "primaryValue": 0.005, "volumePrimaryValue": 100},
                {"id": "chaos", "primaryValue": 0.05, "volumePrimaryValue": 50,
                 "sparkline": {"totalChange": 2.0, "data": [0, 1, 2]}},
                {"id": "divine", "primaryValue": 1.0, "volumePrimaryValue": 500},
            ],
        }
    return {"items": [{"id": f"{category}-x", "name": f"{category} X"}],
            "lines": [{"id": f"{category}-x", "primaryValue": 0.01, "volumePrimaryValue": 1}]}


def _db() -> MarketDatabase:
    return MarketDatabase(Path(tempfile.mkdtemp()) / "t.db")


class Ipv4FallbackTests(unittest.TestCase):
    def test_connect_error_retries_over_ipv4(self):
        def broken(request):
            raise httpx.ConnectError("[Errno 101] Network is unreachable", request=request)

        ipv4_calls = []

        def ipv4_ok(request):
            ipv4_calls.append(request.url.params["type"])
            return httpx.Response(200, json=_payload(request.url.params["type"]))

        with self.assertLogs("poe2_market_ml.fetcher", level="WARNING") as logs:
            data = PoeNinjaFetcher(
                _db(), transport=httpx.MockTransport(broken),
                ipv4_transport=httpx.MockTransport(ipv4_ok),
                sleep=lambda _: None).fetch_all("Standard")
        self.assertEqual(data.errors, [])
        self.assertIn("chaos", data.by_id)
        self.assertEqual(sorted(ipv4_calls), sorted(EXCHANGE_CATEGORIES))
        # The log carries the real detail, not a bare "ConnectError".
        self.assertTrue(any("Errno 101" in line for line in logs.output), logs.output)

    def test_http_error_does_not_trigger_ipv4_fallback(self):
        ipv4_calls = []

        def ipv4(request):
            ipv4_calls.append(1)
            return httpx.Response(200, json=_payload(request.url.params["type"]))

        data = PoeNinjaFetcher(
            _db(), transport=httpx.MockTransport(lambda r: httpx.Response(503)),
            ipv4_transport=httpx.MockTransport(ipv4),
            sleep=lambda _: None).fetch_all("Standard")
        self.assertEqual(ipv4_calls, [])
        http_errors = [e for e in data.errors if "HTTP 503" in e]
        self.assertEqual(len(http_errors), len(EXCHANGE_CATEGORIES))


class SpinboxArrowTests(unittest.TestCase):
    def test_theme_references_existing_arrow_images(self):
        for sub in ("QSpinBox::up-arrow", "QSpinBox::down-arrow", "QComboBox::down-arrow"):
            self.assertIn(sub, THEME)
        urls = re.findall(r'image: url\("([^"]+)"\)', THEME)
        self.assertTrue(urls, "theme defines no arrow images")
        for url in urls:
            self.assertTrue(Path(url).is_file(), f"arrow image missing: {url}")

    def test_spinbox_arrows_render_visible(self):
        from PySide6.QtWidgets import QApplication, QSpinBox
        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(THEME)
        # Do not leak the theme into later tests: the advisor layout
        # test measures column widths under the default style.
        self.addCleanup(app.setStyleSheet, "")
        spin = QSpinBox()
        spin.setValue(3)
        spin.resize(160, 48)
        spin.show()
        QApplication.processEvents()
        img = spin.grab().toImage()
        spin.close()
        # Gold chevron pixels in the right-hand button strip. The
        # 0.7.1 theme rendered that strip as a blank dark bar.
        gold = 0
        for x in range(img.width() - 20, img.width()):
            for y in range(img.height()):
                c = img.pixelColor(x, y)
                if c.red() > 150 and c.green() > 110 and c.blue() < 110:
                    gold += 1
        self.assertGreater(gold, 4, "no visible gold arrow pixels in spin box buttons")


def _item(iid, name, cat, ex, vol):
    return MarketItem(iid, name, cat, ex / 250.0, ex, ex / 12.0, vol,
                      "exalted", ex, 1.0, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0])


class MarketMapClickTests(unittest.TestCase):
    def _window(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(THEME)
        self.addCleanup(app.setStyleSheet, "")
        fake = mock.Mock()

        def slow_fetch(*a, **k):
            time.sleep(0.2)
            return MarketData(items=[], rates={}, from_network=False, errors=[])

        fake.fetch_all.side_effect = slow_fetch
        patcher = mock.patch("poe2_market_ml.worker.PoeNinjaFetcher", return_value=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        fallback = mock.patch("poe2_market_ml.worker.load_cached_market", return_value=None)
        fallback.start()
        self.addCleanup(fallback.stop)
        from poe2_market_ml.main import MainWindow
        win = MainWindow()
        win.show()
        QApplication.processEvents()
        self.assertTrue(win._stop_workers())
        items = [
            _item("exalted", "Exalted Orb", "Currency", 1.0, 200000.0),
            _item("chaos", "Chaos Orb", "Currency", 13.3, 198000.0),
            _item("divine", "Divine Orb", "Currency", 299.0, 150000.0),
            # Illiquid and not keep-worthy: hidden by both hide filters.
            _item("perfect-chaos", "Perfect Chaos Orb", "Currency", 553.0, 2.0),
            _item("desert-rune", "Desert Rune", "Runes", 3.2, 5000.0),
        ]
        rates = {"exalt_div": 0.004, "chaos_div": 0.048, "exalts_per_divine": 250.0,
                 "chaos_per_divine": 20.8, "exalts_per_chaos": 12.0}
        win.market = MarketData(items=items, rates=rates, from_network=True, errors=[])
        win.by_id = {it.item_id: it for it in items}
        return app, win

    def test_tile_click_selects_item_despite_filters(self):
        from PySide6.QtWidgets import QApplication
        app, win = self._window()
        try:
            win.resize(1280, 760)
            # Filters that hide Perfect Chaos Orb three ways at once.
            win.adv_cat.setCurrentText("Runes")
            win.adv_search.setText("zzz-no-match")
            win.adv_liquid.setChecked(True)
            win.adv_keep_only.setChecked(True)
            win.refresh_advisor()
            self.assertNotIn("perfect-chaos", [r.item.item_id for r in win.recs])

            win.tabs.setCurrentIndex(7)  # Market Map (built lazily)
            QApplication.processEvents()
            win.refresh_marketmap()
            QApplication.processEvents()
            tile = None
            for btn in win.mm_view._buttons:
                if btn.property("item_id") == "perfect-chaos" and btn.isVisible():
                    tile = btn
                    break
            self.assertIsNotNone(tile, "no Perfect Chaos Orb tile on the map")
            tile.click()
            QApplication.processEvents()

            self.assertEqual(win.tabs.currentIndex(), 0)
            self.assertEqual(win.adv_search.text(), "")
            self.assertEqual(win.adv_cat.currentText(), "Currency")
            self.assertFalse(win.adv_liquid.isChecked())
            self.assertFalse(win.adv_keep_only.isChecked())
            self.assertIsNotNone(win.selected_item)
            self.assertEqual(win.selected_item.item_id, "perfect-chaos")
            self.assertEqual(win.det_name.text(), "Perfect Chaos Orb")
            selected = win.adv_view.selectionModel().selectedRows()
            self.assertEqual(len(selected), 1)
            from poe2_market_ml.ui.widgets import OBJ_ROLE
            rec = win.adv_proxy.data(selected[0], OBJ_ROLE)
            self.assertEqual(rec.item.item_id, "perfect-chaos")
        finally:
            win._stop_workers()
            win.close()
            QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
