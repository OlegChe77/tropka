"""Адреса для QR и сертификат при смене сети."""
import asyncio
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from most import netutil, service
from most.certs import _cert_ips, ensure_cert
from most.netutil import Net


def adapter(ip, name, descr="", type=6, gateway=False, metric=25):
    return {"ip": ip, "name": name, "descr": descr, "type": type, "gateway": gateway,
            "metric": metric}


class NetworksTest(unittest.TestCase):
    def order(self, *adapters):
        with mock.patch.object(netutil, "_adapters", return_value=list(adapters)):
            return netutil.lan_ips()

    def test_home_network_before_vpn_and_virtual(self):
        self.assertEqual(self.order(
            adapter("10.8.0.2", "Мой VPN", "WireGuard Tunnel", type=53, gateway=True, metric=5),
            adapter("10.9.0.2", "Ethernet 3", "TAP-Windows Adapter V9", gateway=True, metric=6),
            adapter("192.168.56.1", "Ethernet 2", "VirtualBox Host-Only Ethernet Adapter"),
            adapter("192.168.1.5", "Wi-Fi", type=71, gateway=True, metric=50),
        ), ["192.168.1.5", "192.168.56.1", "10.8.0.2", "10.9.0.2"])

    def test_skips_no_dhcp_address(self):
        self.assertEqual(self.order(adapter("169.254.3.4", "Ethernet"),
                                    adapter("192.168.1.5", "Wi-Fi", type=71)), ["192.168.1.5"])


class CertTest(unittest.TestCase):
    def test_keeps_old_addresses(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            ensure_cert(d, ["192.168.1.5"])
            cert, _ = ensure_cert(d, ["10.0.0.7"])
            self.assertLessEqual({"192.168.1.5", "10.0.0.7"}, set(_cert_ips(cert)))
            before = cert.read_bytes()
            ensure_cert(d, ["192.168.1.5"])  # вернулись домой — сертификат прежний
            self.assertEqual(cert.read_bytes(), before)


class ServiceNetTest(unittest.TestCase):
    def test_network_appears_after_start(self):
        """Программу запустили без сети: QR и сертификат обновляются, когда сеть появилась."""
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            with mock.patch.object(service, "lan_networks", return_value=[]) as nets:
                s = service.BridgeService(host="127.0.0.1", port=0, data_dir=d, downloads=d / "in")
                s._local = False
                s.nets = []
                s.start()
                try:
                    self.assertFalse(s.refresh_nets())
                    nets.return_value = [Net("192.168.7.7", "Wi-Fi")]
                    self.assertTrue(s.refresh_nets())
                    self.assertEqual(s.ips, ["192.168.7.7"])
                    asyncio.run_coroutine_threadsafe(asyncio.sleep(0.05), s._loop).result(5)
                    pem = ssl.get_server_certificate(("127.0.0.1", s.bridge.port))
                    got = d / "got.pem"
                    got.write_text(pem)
                    self.assertIn("192.168.7.7", _cert_ips(got))
                    s.set_plain(True)
                finally:
                    s.stop()
                s = service.BridgeService(host="127.0.0.1", port=0, data_dir=d, downloads=d / "in")
                s.start()
                try:
                    self.assertTrue(s.bridge.plain_port)  # выбор запомнился
                finally:
                    s.stop()


if __name__ == "__main__":
    unittest.main()
