# SPDX-License-Identifier: GPL-3.0-only
"""Check the public port summary against real core configuration formats."""
import json
from pathlib import Path
import sys
import unittest

PROXY = Path(__file__).resolve().parents[2] / "es/proxy"
sys.path.insert(0, str(PROXY))
from proxy_config import render_with_meta


class ProxySettingsTests(unittest.TestCase):
    def test_packaged_local_settings(self):
        for core, name in (("mihomo", "config.yaml"), ("sing-box", "config.json")):
            config = (PROXY / core / name).read_text()
            _, meta = render_with_meta(core, config, "controller")
            self.assertEqual(meta["ports"], [{"type": "mixed", "port": 7890}])

    def test_application_ports_are_separate_from_controller_and_transparent_ports(self):
        config = {"port": 17890, "socks-port": 17891, "mixed-port": 0, "redir-port": 7892,
                  "external-controller": "127.0.0.1:19090", "listeners": [
                      {"name": "local", "type": "mixed", "port": "17892-17894"}]}
        _, meta = render_with_meta("mihomo", json.dumps(config), "controller")
        self.assertEqual(meta["port"], 19090)
        self.assertEqual(meta["ports"], [{"type": "http", "port": 17890},
                                         {"type": "socks", "port": 17891},
                                         {"type": "mixed", "port": "17892-17894"}])

    def test_inbound_summary_excludes_operator_details(self):
        config = {"inbounds": [
            {"type": "tun", "tag": "tunnel"},
            {"type": "mixed", "listen_port": 17891, "users": [{"username": "owner", "password": "example"}]},
            {"type": "http", "listen_port": 18443, "tls": {"enabled": True}},
        ]}
        _, meta = render_with_meta("sing-box", json.dumps(config), "controller")
        self.assertEqual(meta["ports"], [{"type": "mixed", "port": 17891}, {"type": "https", "port": 18443}])
        _, empty = render_with_meta("sing-box", "{}", "controller")
        self.assertEqual(empty["ports"], [])
