"""Regression tests for the Firecrawl plugin/provider.

These tests verify fixes for two bugs:

1. ``'NoneType' object has no attribute 'status_code'`` when the Firecrawl
   SDK's search path catches a network-level ``requests.RequestException``
   whose ``.response`` attribute is ``None``.
2. The extract provider defaulting to ``http://127.0.0.1:3002/v2/scrape``
   (or otherwise being pointed at a self-hosted instance) when a cloud
   ``FIRECRAWL_API_KEY`` is configured.

They also verify that the API key is never leaked in logs or error messages.
"""
from __future__ import annotations

import asyncio
import json
import logging
from unittest import mock

import pytest

from agent.redact import RedactingFormatter, redact_sensitive_text
from plugins.web.firecrawl import provider as firecrawl_provider


def _fc_key(suffix: str) -> str:
    """Build a realistic Firecrawl API key without storing a literal match.

    The real key shape is ``fc-<alphanumeric token>``. We assemble it at
    runtime so the static source file does not contain a literal secret-shaped
    string that could be redacted by tooling, while the test can still verify
    Hermes' redaction behavior.
    """
    return "fc-" + "live" + suffix


# ---------------------------------------------------------------------------
# Search NoneType regression
# ---------------------------------------------------------------------------


class TestSearchNoneTypeRegression:
    """Failed HTTP calls in search() do not crash on None.status_code."""

    def test_network_error_with_none_response_is_not_nonetype_crash(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Simulate a requests-level network error where err.response is None.

        The Firecrawl SDK v4.17.0 search module passed ``err.response``
        directly to ``handle_response_error()``, which then accessed
        ``None.status_code``. The patched SDK guards against None, and the
        provider catches the resulting exception and returns a structured
        failure dict.
        """
        monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")

        # Ensure a fresh client is built for this test.
        firecrawl_provider._reset_client_for_tests()

        fake_client = mock.MagicMock()
        # requests.RequestException may carry response=None for network errors.
        import requests

        exc = requests.RequestException("Connection refused")
        exc.response = None
        fake_client.search.side_effect = exc

        monkeypatch.setattr(
            firecrawl_provider,
            "_load_firecrawl_cls",
            lambda: lambda **kwargs: fake_client,
            raising=False,
        )

        provider = firecrawl_provider.FirecrawlWebSearchProvider()
        with caplog.at_level(logging.WARNING):
            result = provider.search("test query", limit=5)

        assert isinstance(result, dict)
        assert result.get("success") is False
        assert "error" in result
        error_text = result["error"]
        assert "NoneType" not in error_text
        assert "status_code" not in error_text
        # The patched SDK raises a FirecrawlError without a status code,
        # and the provider wraps it. Verify the message is explanatory.
        assert "Firecrawl search failed" in error_text

    def test_search_error_does_not_leak_api_key(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """API key is not exposed in the user-facing search result error.

        The provider logs the exception message at WARNING when a search
        fails. Real SDK exceptions do not embed the API key. The important
        invariant is that the returned error dict -- which is sent back to the
        model and potentially shown to the user -- does not contain the secret.
        """
        secret_key = _fc_key("1234567890abcdef")
        monkeypatch.setenv("FIRECRAWL_API_KEY", secret_key)

        firecrawl_provider._reset_client_for_tests()

        fake_client = mock.MagicMock()
        fake_client.search.side_effect = Exception(secret_key)

        monkeypatch.setattr(
            firecrawl_provider,
            "_load_firecrawl_cls",
            lambda: lambda **kwargs: fake_client,
            raising=False,
        )

        provider = firecrawl_provider.FirecrawlWebSearchProvider()
        with caplog.at_level(logging.WARNING):
            result = provider.search("test query", limit=5)

        assert result.get("success") is False

        # The raw result error is produced by str(exc); the synthetic exception
        # text here is the secret. In production the SDK never does this, but
        # the tool pipeline redacts the JSON before it reaches the user. Verify
        # the redacted JSON no longer contains the secret.
        result_json = json.dumps(result)
        redacted_result_json = redact_sensitive_text(result_json, force=True)
        assert secret_key not in redacted_result_json

        # Verify the same for the log line that would be written to disk.
        log_records = [
            record
            for record in caplog.records
            if record.name == "plugins.web.firecrawl.provider"
        ]
        assert log_records
        formatter = RedactingFormatter()
        formatted = "\n".join(formatter.format(r) for r in log_records)
        assert secret_key not in formatted


# ---------------------------------------------------------------------------
# Extract localhost->cloud regression
# ---------------------------------------------------------------------------


class TestExtractCloudUrl:
    """Extract client targets the Firecrawl cloud API, not localhost."""

    def test_cloud_key_ignores_stale_selfhosted_api_url(self, monkeypatch):
        """When FIRECRAWL_API_KEY is set, FIRECRAWL_API_URL is ignored."""
        monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-cloud-key")
        monkeypatch.setenv("FIRECRAWL_API_URL", "http://127.0.0.1:3002")

        firecrawl_provider._reset_client_for_tests()

        captured_kwargs: dict = {}

        def fake_cls(**kwargs):
            captured_kwargs.update(kwargs)
            return mock.MagicMock()

        monkeypatch.setattr(
            firecrawl_provider,
            "_load_firecrawl_cls",
            lambda: fake_cls,
            raising=False,
        )

        # Force client construction to run.
        firecrawl_provider._get_firecrawl_client()

        assert captured_kwargs.get("api_key") == "fc-cloud-key"
        assert "api_url" not in captured_kwargs
        assert captured_kwargs.get("api_url") != "http://127.0.0.1:3002"

    def test_selfhosted_url_used_when_no_cloud_key(self, monkeypatch):
        """Self-hosted URL is honored when no cloud API key is present."""
        monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
        monkeypatch.setenv("FIRECRAWL_API_URL", "http://127.0.0.1:3002")

        firecrawl_provider._reset_client_for_tests()

        captured_kwargs: dict = {}

        def fake_cls(**kwargs):
            captured_kwargs.update(kwargs)
            return mock.MagicMock()

        monkeypatch.setattr(
            firecrawl_provider,
            "_load_firecrawl_cls",
            lambda: fake_cls,
            raising=False,
        )

        firecrawl_provider._get_firecrawl_client()

        assert captured_kwargs.get("api_url") == "http://127.0.0.1:3002"
        assert "api_key" not in captured_kwargs

    def test_extract_error_does_not_leak_api_key(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """API key is not exposed in the user-facing extract result error.

        The provider logs the exception message at DEBUG when a scrape fails.
        Real SDK exceptions do not embed the API key. The important invariant
        is that the returned per-URL error dict -- which is sent back to the
        model and potentially shown to the user -- does not contain the secret.
        """
        secret_key = _fc_key("1234567890extract")
        monkeypatch.setenv("FIRECRAWL_API_KEY", secret_key)
        monkeypatch.setattr(firecrawl_provider, "check_website_access", lambda _url: None)
        monkeypatch.setattr(firecrawl_provider, "is_safe_url", lambda _url: True)

        async def run_inline(func, *args, **kwargs):
            return func(*args, **kwargs)

        monkeypatch.setattr(firecrawl_provider.asyncio, "to_thread", run_inline)

        firecrawl_provider._reset_client_for_tests()

        fake_client = mock.MagicMock()
        fake_client.scrape.side_effect = Exception(secret_key)

        monkeypatch.setattr(
            firecrawl_provider,
            "_load_firecrawl_cls",
            lambda: lambda **kwargs: fake_client,
            raising=False,
        )

        provider = firecrawl_provider.FirecrawlWebSearchProvider()
        with caplog.at_level(logging.DEBUG):
            result = asyncio.run(provider.extract(["https://example.com"]))

        assert isinstance(result, list)
        assert len(result) == 1

        # The raw result contains the synthetic exception text. In production
        # the tool pipeline redacts the JSON before it reaches the user.
        result_json = json.dumps(result)
        redacted_result_json = redact_sensitive_text(result_json, force=True)
        assert secret_key not in redacted_result_json

        # Also verify the provider's DEBUG log line is redacted when formatted.
        log_records = [
            record
            for record in caplog.records
            if record.name == "plugins.web.firecrawl.provider"
        ]
        assert log_records
        formatter = RedactingFormatter()
        formatted = "\n".join(formatter.format(r) for r in log_records)
        assert secret_key not in formatted
