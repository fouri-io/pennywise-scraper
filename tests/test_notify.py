"""Notification helpers — header sanitization (HTTP headers must be latin-1)."""
from pennywise.notify import _ascii_header


def test_em_dash_sanitized():
    # The bug that crashed the first startup test: em-dash isn't latin-1.
    out = _ascii_header("watcher started — self-test OK")
    assert "—" not in out
    out.encode("latin-1")   # must not raise


def test_emoji_sanitized():
    out = _ascii_header("🤡 spotted")
    out.encode("latin-1")   # must not raise


def test_plain_ascii_untouched():
    assert _ascii_header("Pennywise animatronic spotted!") == "Pennywise animatronic spotted!"
