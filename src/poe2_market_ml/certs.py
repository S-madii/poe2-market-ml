"""Bundled CA bundle for TLS.

The Linux release is built on Ubuntu, so the bundled OpenSSL looks
for Ubuntu's CA cert path. On another distro (Arch was the one that
bit) that path does not exist, and every HTTPS request fails with
``SSLCertVerificationError: unable to get local issuer certificate``
— even though curl works fine, because curl uses the system store.

The fix: point ``SSL_CERT_FILE`` at the certifi bundle shipped inside
the app (``_internal/certifi/cacert.pem`` in the packaged build), so
TLS verification stops depending on where the build machine kept its
CA certs. Python's ``ssl.create_default_context`` — which the fetcher
uses — reads ``SSL_CERT_FILE`` when it loads the default certs.

A user-set ``SSL_CERT_FILE`` always wins (``setdefault`` only), so a
corporate proxy CA or a custom store is never overridden. If certifi
cannot be imported or its bundle file is missing, the environment is
left alone and a warning is logged — startup never fails over this.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("poe2_market_ml.certs")


def ensure_bundled_ca_bundle() -> str | None:
    """Point SSL_CERT_FILE at the bundled certifi bundle, unless set.

    Returns the path now in effect (user-set or bundled), or None when
    nothing was set — certifi missing or its bundle file absent.
    Idempotent: a second call changes nothing.
    """
    existing = os.environ.get("SSL_CERT_FILE", "").strip()
    if existing:
        return existing
    try:
        import certifi
    except ImportError:
        log.warning("certifi is not installed; TLS keeps the system CA store")
        return None
    try:
        bundle = Path(certifi.where())
    except Exception:
        log.warning("could not locate the bundled CA certs; TLS keeps the system CA store")
        return None
    if not bundle.is_file():
        log.warning("bundled CA bundle %s does not exist; TLS keeps the system CA store", bundle)
        return None
    os.environ.setdefault("SSL_CERT_FILE", str(bundle))
    log.info("using bundled CA bundle %s", bundle)
    return str(bundle)
