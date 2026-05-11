"""Shared fixtures for itl-provisioner CLI tests."""
from __future__ import annotations

import pytest
from click.testing import CliRunner


@pytest.fixture()
def runner() -> CliRunner:
    """Click test runner — captures stdout/stderr, never prompts."""
    return CliRunner()


@pytest.fixture()
def fake_hw() -> dict:
    return {
        "uuid":    "11111111-2222-3333-4444-555555555555",
        "serial":  "SN-TEST-001",
        "product": "QEMU Standard PC",
        "mac":     "aa:bb:cc:dd:ee:ff",
    }


@pytest.fixture()
def fake_disks() -> list[dict]:
    return [
        {"dev": "/dev/sda", "name": "sda", "size_gb": 40.0, "model": "QEMU HARDDISK"},
    ]


@pytest.fixture()
def fake_gpus() -> list[dict]:
    return []


@pytest.fixture()
def fake_reg_response() -> dict:
    return {
        "machine_id": "mach-abc123",
        "iso_url":    "https://reg.example.com/iso/talos.iso",
        "config_url": "https://reg.example.com/config/mach-abc123",
    }
