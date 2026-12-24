"""Shared fixtures."""

import pytest
from homeassistant.components.http import ban


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations in every test."""
    return


@pytest.fixture(autouse=True)
def isolated_ban_file(tmp_path, monkeypatch):
    """Never let one test's bans leak into the next through ip_bans.yaml."""
    monkeypatch.setattr(ban, "IP_BANS_FILE", str(tmp_path / "ip_bans.yaml"))
