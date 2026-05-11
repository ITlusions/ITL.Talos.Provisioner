"""Tests for network helpers — all subprocess calls mocked."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from itl_provisioner.network import get_ip, setup_network, _wait_for_carrier, _physical_ifaces


class TestGetIp:
    def test_returns_ip_when_present(self):
        stdout = "2: eth0: <BROADCAST>\n    inet 192.168.1.50/24 scope global eth0\n"
        with patch("itl_provisioner.network._run") as mock_run:
            mock_run.return_value = MagicMock(stdout=stdout)
            assert get_ip() == "192.168.1.50"

    def test_returns_empty_when_no_ip(self):
        with patch("itl_provisioner.network._run") as mock_run:
            mock_run.return_value = MagicMock(stdout="lo: <LOOPBACK>\n")
            assert get_ip() == ""


class TestPhysicalIfaces:
    def test_excludes_loopback_and_virtual(self, tmp_path):
        # create fake /sys/class/net entries
        for name in ("lo", "sit0", "eth0", "eth1", "tunl0"):
            (tmp_path / name).mkdir()
        with patch("itl_provisioner.network.Path", return_value=tmp_path):
            ifaces = _physical_ifaces()
        assert "lo" not in ifaces
        assert "sit0" not in ifaces
        assert "tunl0" not in ifaces
        assert "eth0" in ifaces

    def test_eth_sorted_first(self, tmp_path):
        for name in ("zzz0", "eth0", "sit0"):
            (tmp_path / name).mkdir()
        with patch("itl_provisioner.network.Path", return_value=tmp_path):
            ifaces = _physical_ifaces()
        assert ifaces[0] == "eth0"


class TestWaitForCarrier:
    def test_returns_true_when_carrier_present(self, tmp_path):
        carrier = tmp_path / "carrier"
        carrier.write_text("1\n")
        with patch("itl_provisioner.network.Path", side_effect=lambda p: carrier if "carrier" in str(p) else MagicMock()):
            assert _wait_for_carrier("eth0", timeout=1) is True

    def test_returns_false_when_no_carrier(self, tmp_path):
        carrier = tmp_path / "carrier"
        carrier.write_text("0\n")
        with patch("itl_provisioner.network.Path", side_effect=lambda p: carrier if "carrier" in str(p) else MagicMock()):
            assert _wait_for_carrier("eth0", timeout=0) is False


class TestSetupNetwork:
    def _make_patches(self, *, ip_side_effect, which_side_effect=None, run_side_effect=None):
        """Helper to build the common set of patches for setup_network tests."""
        which_fn = which_side_effect or (lambda c: c if c == "udhcpc" else None)
        return {
            "get_ip": patch("itl_provisioner.network.get_ip", side_effect=ip_side_effect),
            "which":  patch("itl_provisioner.network.shutil.which", side_effect=which_fn),
            "ifaces": patch("itl_provisioner.network._physical_ifaces", return_value=["eth0"]),
            "carrier": patch("itl_provisioner.network._wait_for_carrier", return_value=True),
            "sleep":  patch("itl_provisioner.network.time.sleep"),
            "run":    patch("itl_provisioner.network._run",
                           side_effect=run_side_effect or (lambda cmd, **kw: MagicMock(returncode=0, stdout=""))),
        }

    def test_returns_true_if_ip_already_set(self):
        with patch("itl_provisioner.network.get_ip", return_value="10.0.0.1"):
            assert setup_network() is True

    def test_tries_udhcpc_on_alpine(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return MagicMock(returncode=0, stdout="")

        patches = self._make_patches(
            ip_side_effect=["", "10.0.0.5"] + ["10.0.0.5"] * 10,
            run_side_effect=fake_run,
        )
        with patches["get_ip"], patches["which"], patches["ifaces"], \
             patches["carrier"], patches["sleep"], patches["run"]:
            result = setup_network()

        assert result is True
        udhcpc_calls = [c for c in calls if c and c[0] == "udhcpc"]
        assert udhcpc_calls, "udhcpc should have been called"
        assert not any(c for c in calls if c and c[0] == "dhcpcd"), "dhcpcd must not be called on Alpine"

    def test_udhcpc_uses_foreground_flag(self):
        """udhcpc must use -f (foreground) not -n (abort on failure)."""
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return MagicMock(returncode=0, stdout="")

        patches = self._make_patches(
            ip_side_effect=["", "10.0.0.5"] + ["10.0.0.5"] * 10,
            run_side_effect=fake_run,
        )
        with patches["get_ip"], patches["which"], patches["ifaces"], \
             patches["carrier"], patches["sleep"], patches["run"]:
            setup_network()

        udhcpc_calls = [c for c in calls if c and c[0] == "udhcpc"]
        assert udhcpc_calls
        flags = udhcpc_calls[0]
        assert "-f" in flags, "udhcpc must run in foreground (-f)"
        assert "-n" not in flags, "udhcpc must not use -n (abort on no lease)"

    def test_skips_iface_without_carrier(self):
        """Interfaces with no carrier should not trigger udhcpc."""
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return MagicMock(returncode=0, stdout="")

        with patch("itl_provisioner.network.get_ip", side_effect=[""] * 10), \
             patch("itl_provisioner.network.shutil.which", side_effect=lambda c: c if c == "udhcpc" else None), \
             patch("itl_provisioner.network._physical_ifaces", return_value=["eth0"]), \
             patch("itl_provisioner.network._wait_for_carrier", return_value=False), \
             patch("itl_provisioner.network.time.sleep"), \
             patch("itl_provisioner.network._run", side_effect=fake_run):
            result = setup_network()

        udhcpc_calls = [c for c in calls if c and c[0] == "udhcpc"]
        assert not udhcpc_calls, "udhcpc must not run when carrier is absent"
        assert result is False

    def test_returns_false_when_no_dhcp_client(self):
        with patch("itl_provisioner.network.get_ip", return_value=""), \
             patch("itl_provisioner.network.shutil.which", return_value=None), \
             patch("itl_provisioner.network._physical_ifaces", return_value=["eth0"]), \
             patch("itl_provisioner.network._wait_for_carrier", return_value=True), \
             patch("itl_provisioner.network.time.sleep"):
            result = setup_network()
        assert result is False
