"""Tests for `itl-provision detect`."""
from __future__ import annotations

import json
from unittest.mock import patch

from click.testing import CliRunner

from itl_provisioner.cli import cli


def _invoke(runner: CliRunner, *args):
    return runner.invoke(cli, list(args), catch_exceptions=False)


_BANNER = "itl_provisioner.cli.banner"


class TestDetect:
    def test_detect_table_output(self, runner, fake_hw, fake_disks, fake_gpus):
        with (
            patch("itl_provisioner.cli.hw_identity", return_value=fake_hw),
            patch("itl_provisioner.cli.detect_gpus", return_value=fake_gpus),
            patch("itl_provisioner.cli.detect_disks", return_value=fake_disks),
            patch("itl_provisioner.cli.get_ip", return_value="192.168.1.10"),
            patch(_BANNER),
        ):
            result = _invoke(runner, "detect")
        assert result.exit_code == 0
        assert "11111111-2222-3333-4444-555555555555" in result.output
        assert "QEMU Standard PC" in result.output
        assert "192.168.1.10" in result.output
        assert "sda" in result.output
        assert "40.0 GB" in result.output

    def test_detect_json_output(self, runner, fake_hw, fake_disks, fake_gpus):
        with (
            patch("itl_provisioner.cli.hw_identity", return_value=fake_hw),
            patch("itl_provisioner.cli.detect_gpus", return_value=fake_gpus),
            patch("itl_provisioner.cli.detect_disks", return_value=fake_disks),
            patch("itl_provisioner.cli.get_ip", return_value="10.0.0.5"),
        ):
            result = _invoke(runner, "detect", "--json")
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["hw"]["uuid"] == "11111111-2222-3333-4444-555555555555"
        assert data["ip"] == "10.0.0.5"
        assert data["gpus"] == []
        assert len(data["disks"]) == 1

    def test_detect_no_network(self, runner, fake_hw, fake_disks, fake_gpus):
        with (
            patch("itl_provisioner.cli.hw_identity", return_value=fake_hw),
            patch("itl_provisioner.cli.detect_gpus", return_value=fake_gpus),
            patch("itl_provisioner.cli.detect_disks", return_value=fake_disks),
            patch("itl_provisioner.cli.get_ip", return_value=""),
            patch(_BANNER),
        ):
            result = _invoke(runner, "detect")
        assert result.exit_code == 0
        assert "not configured" in result.output

    def test_detect_with_gpu(self, runner, fake_hw, fake_disks):
        gpus = [{"name": "NVIDIA A100", "vendor_id": "10de", "device_id": "20b2", "class": "0x0300"}]
        with (
            patch("itl_provisioner.cli.hw_identity", return_value=fake_hw),
            patch("itl_provisioner.cli.detect_gpus", return_value=gpus),
            patch("itl_provisioner.cli.detect_disks", return_value=fake_disks),
            patch("itl_provisioner.cli.get_ip", return_value=""),
            patch(_BANNER),
        ):
            result = _invoke(runner, "detect")
        assert result.exit_code == 0
        assert "NVIDIA A100" in result.output
