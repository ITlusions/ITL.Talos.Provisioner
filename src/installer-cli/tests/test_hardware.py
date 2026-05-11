"""Tests for hardware detection helpers (no real /sys needed)."""
from __future__ import annotations

from unittest.mock import MagicMock, mock_open, patch

import pytest

from itl_provisioner.hardware import detect_disks, detect_gpus, hw_identity


class TestHwIdentity:
    def test_returns_expected_keys(self):
        with (
            patch("builtins.open", mock_open(read_data="test-value\n")),
            patch("itl_provisioner.hardware.subprocess.run") as mock_run,
        ):
            mock_run.return_value = MagicMock(returncode=0, stdout="link/ether aa:bb:cc:dd:ee:ff brd\n")
            hw = hw_identity()
        assert set(hw.keys()) >= {"uuid", "serial", "product", "mac"}

    def test_fallback_on_missing_dmi(self):
        """Missing DMI files should not raise — returns empty string."""
        with (
            patch("builtins.open", side_effect=OSError("no such file")),
            patch("itl_provisioner.hardware.subprocess.run") as mock_run,
        ):
            mock_run.return_value = MagicMock(returncode=1, stdout="")
            hw = hw_identity()
        assert isinstance(hw["uuid"], str)
        assert isinstance(hw["mac"], str)


class TestDetectDisks:
    def test_no_sys_block(self, tmp_path):
        """If /sys/block doesn't exist, returns []."""
        with patch("itl_provisioner.hardware.Path") as MockPath:
            mock_sys = MagicMock()
            mock_sys.exists.return_value = False
            MockPath.return_value = mock_sys
            result = detect_disks()
        assert result == []

    def test_skips_loop_devices(self):
        """loop, ram, dm-, sr devices are skipped."""
        # Use real objects with .name so sorted() works
        class FakeEntry:
            def __init__(self, name: str) -> None:
                self.name = name
            def __lt__(self, other):
                return self.name < other.name

        fake_entries = [FakeEntry(n) for n in ("loop0", "ram0", "dm-0", "sr0")]

        with patch("itl_provisioner.hardware.Path") as MockPath:
            mock_block = MagicMock()
            mock_block.exists.return_value = True
            mock_block.iterdir.return_value = iter(fake_entries)
            MockPath.return_value = mock_block
            result = detect_disks()
        assert result == []


class TestDetectGPUs:
    def test_no_pci_sysfs(self, tmp_path):
        """If /sys/bus/pci/devices is empty, returns []."""
        with patch("itl_provisioner.hardware.Path") as MockPath:
            mock_pci = MagicMock()
            mock_pci.iterdir.return_value = []
            MockPath.return_value = mock_pci
            result = detect_gpus()
        assert result == []
