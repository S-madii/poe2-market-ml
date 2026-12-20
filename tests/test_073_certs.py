"""0.7.3 fix: TLS uses the bundled certifi CA bundle on non-Ubuntu Linux.

The release is built on Ubuntu, so the bundled OpenSSL looks for
Ubuntu's CA cert path and every HTTPS request failed on Arch with
SSLCertVerificationError, while curl worked. Startup now points
SSL_CERT_FILE at the certifi bundle shipped inside the app.
"""
import os
import ssl
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import certifi

from poe2_market_ml.certs import ensure_bundled_ca_bundle
from poe2_market_ml.data.fetcher import _http_client


class TestBundledCaBundle(unittest.TestCase):
    def test_unset_env_resolves_to_bundled_certifi_path(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SSL_CERT_FILE", None)
            result = ensure_bundled_ca_bundle()
            self.assertEqual(result, certifi.where())
            self.assertEqual(os.environ.get("SSL_CERT_FILE"), certifi.where())
        self.assertTrue(Path(certifi.where()).is_file())

    def test_user_set_value_wins(self):
        custom = "/home/user/corporate-ca.pem"
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": custom}):
            result = ensure_bundled_ca_bundle()
            self.assertEqual(result, custom)
            self.assertEqual(os.environ.get("SSL_CERT_FILE"), custom)

    def test_missing_bundle_leaves_env_alone(self):
        fake = mock.Mock()
        fake.where.return_value = "/nonexistent/cacert.pem"
        with mock.patch.dict(sys.modules, {"certifi": fake}):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("SSL_CERT_FILE", None)
                result = ensure_bundled_ca_bundle()
                self.assertIsNone(result)
                self.assertNotIn("SSL_CERT_FILE", os.environ)

    def test_certifi_not_importable_leaves_env_alone(self):
        with mock.patch.dict(sys.modules, {"certifi": None}):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("SSL_CERT_FILE", None)
                result = ensure_bundled_ca_bundle()
                self.assertIsNone(result)
                self.assertNotIn("SSL_CERT_FILE", os.environ)

    def test_default_ssl_context_loads_the_bundled_certs(self):
        # This is the mechanism the fix relies on: the fetcher verifies
        # with ssl.create_default_context(), which reads SSL_CERT_FILE.
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SSL_CERT_FILE", None)
            ensure_bundled_ca_bundle()
            ctx = ssl.create_default_context()
        self.assertTrue(ctx.get_ca_certs(), "default context loaded no CA certs")

    def test_http_client_sets_bundled_ca_before_connecting(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SSL_CERT_FILE", None)
            transport = mock.Mock()
            client = _http_client(transport=transport)
            client.close()
            self.assertEqual(os.environ.get("SSL_CERT_FILE"), certifi.where())


if __name__ == "__main__":
    unittest.main()
