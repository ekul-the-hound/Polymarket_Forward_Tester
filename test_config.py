"""Tests for config.py."""

from __future__ import annotations

import logging

import pytest

from config import (
    AppConfig,
    APIConfig,
    Settings,
    configure_logging,
    env_bool,
    env_float,
    env_int,
    env_str,
    load_settings,
)


# ---------------------------------------------------------------------------
# Env helpers
# ---------------------------------------------------------------------------


class TestEnvStr:
    def test_default_when_unset(self, monkeypatch):
        monkeypatch.delenv("MY_VAR", raising=False)
        assert env_str("MY_VAR", "default") == "default"

    def test_returns_value(self, monkeypatch):
        monkeypatch.setenv("MY_VAR", "actual")
        assert env_str("MY_VAR", "default") == "actual"

    def test_empty_uses_default(self, monkeypatch):
        monkeypatch.setenv("MY_VAR", "")
        assert env_str("MY_VAR", "default") == "default"


class TestEnvBool:
    @pytest.mark.parametrize(
        "value,expected",
        [("true", True), ("True", True), ("1", True), ("yes", True), ("on", True),
         ("Y", True), ("false", False), ("0", False), ("no", False), ("", False),
         ("random", False)],
    )
    def test_values(self, monkeypatch, value, expected):
        monkeypatch.setenv("BOOL_VAR", value)
        assert env_bool("BOOL_VAR", False) == expected if value else env_bool("BOOL_VAR", False) is False

    def test_default(self, monkeypatch):
        monkeypatch.delenv("BOOL_VAR", raising=False)
        assert env_bool("BOOL_VAR", True) is True
        assert env_bool("BOOL_VAR", False) is False


class TestEnvFloat:
    def test_valid(self, monkeypatch):
        monkeypatch.setenv("F", "3.14")
        assert env_float("F", 0.0) == 3.14

    def test_invalid_returns_default(self, monkeypatch):
        monkeypatch.setenv("F", "not a number")
        assert env_float("F", 99.0) == 99.0

    def test_unset(self, monkeypatch):
        monkeypatch.delenv("F", raising=False)
        assert env_float("F", 1.5) == 1.5

    def test_empty(self, monkeypatch):
        monkeypatch.setenv("F", "")
        assert env_float("F", 1.5) == 1.5


class TestEnvInt:
    def test_valid(self, monkeypatch):
        monkeypatch.setenv("I", "42")
        assert env_int("I", 0) == 42

    def test_invalid(self, monkeypatch):
        monkeypatch.setenv("I", "abc")
        assert env_int("I", 7) == 7

    def test_float_string_invalid(self, monkeypatch):
        monkeypatch.setenv("I", "3.14")
        assert env_int("I", 5) == 5


# ---------------------------------------------------------------------------
# load_settings
# ---------------------------------------------------------------------------


class TestLoadSettings:
    def test_no_config_file_uses_defaults(self, tmp_path):
        settings = load_settings(tmp_path / "missing.yaml")
        assert isinstance(settings, Settings)
        assert settings.app.initial_balance == AppConfig.initial_balance
        assert settings.api.clob_url == APIConfig.clob_url
        assert settings.strategies == []
        assert settings.log_level == "WARNING"

    def test_loads_yaml(self, tmp_path):
        f = tmp_path / "cfg.yaml"
        f.write_text(
            """
app:
  initial_balance: 5000.0
  poll_interval_s: 2.5
api:
  clob_url: https://custom.example.com
strategies:
  - name: Test
    target_market: btc
    params: {threshold: 0.5}
""".strip()
        )
        settings = load_settings(f)
        assert settings.app.initial_balance == 5000.0
        assert settings.app.poll_interval_s == 2.5
        assert settings.api.clob_url == "https://custom.example.com"
        assert len(settings.strategies) == 1

    def test_env_overrides_yaml(self, tmp_path, monkeypatch):
        f = tmp_path / "cfg.yaml"
        f.write_text("app:\n  initial_balance: 1000.0\n")
        monkeypatch.setenv("INITIAL_BALANCE", "2500.0")
        settings = load_settings(f)
        assert settings.app.initial_balance == 2500.0

    def test_use_mock_data_from_env(self, tmp_path, monkeypatch):
        monkeypatch.setenv("USE_MOCK_DATA", "true")
        settings = load_settings(tmp_path / "missing.yaml")
        assert settings.api.use_mock_data is True

    def test_api_key_from_env(self, tmp_path, monkeypatch):
        monkeypatch.setenv("POLYMARKET_API_KEY", "secret-key-123")
        settings = load_settings(tmp_path / "missing.yaml")
        assert settings.api.api_key == "secret-key-123"

    def test_invalid_log_level_falls_back(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LOG_LEVEL", "BOGUS")
        settings = load_settings(tmp_path / "missing.yaml")
        assert settings.log_level == "WARNING"

    def test_valid_log_level(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LOG_LEVEL", "debug")
        settings = load_settings(tmp_path / "missing.yaml")
        assert settings.log_level == "DEBUG"

    def test_malformed_yaml_returns_defaults(self, tmp_path):
        f = tmp_path / "bad.yaml"
        f.write_text("this: is: not: valid: yaml: [\n")
        settings = load_settings(f)
        # Should fall back to defaults rather than crash
        assert settings.app.initial_balance == AppConfig.initial_balance

    def test_strategies_not_list_ignored(self, tmp_path):
        f = tmp_path / "cfg.yaml"
        f.write_text("strategies:\n  not_a_list: true\n")
        settings = load_settings(f)
        assert settings.strategies == []


# ---------------------------------------------------------------------------
# configure_logging
# ---------------------------------------------------------------------------


class TestConfigureLogging:
    def test_sets_level(self):
        configure_logging("INFO")
        # root logger should accept INFO after this — just ensure no crash
        logging.getLogger().info("test")

    def test_invalid_level_safe(self):
        # Should not raise even with bad input
        configure_logging("BOGUS")
