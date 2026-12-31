#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests: no network, no token, no real account required."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import zdty
import zdty_fabricate as F
import zdty_login as L
import zdty_sign as S


FAKE_TOKEN = (
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIzMjcwMDAwMDAxIn0.sig."
    "AAAANJT+3GLDX5H5U6bYC3KzSWsA9a9pINrxDtOsjLTWY7rS6ndkSOClNrM0FbJ5fzsOA==."
    "1799500000000"
)


class GenerateRecordTests(unittest.TestCase):
    def test_generated_record_is_self_consistent(self):
        js = F.generate_record(
            "sport-test-0001", "2026-12-20 16:53:24",
            xh="3270000001", phone_version="TestDevice|6.0.3",
        )
        self.assertEqual(js["sportImages"], "")
        self.assertGreaterEqual(float(js["odometer"]), 3.00)
        self.assertLessEqual(float(js["odometer"]), 3.20)
        self.assertGreaterEqual(float(js["stepMinute"]), 60.0)
        self.assertLessEqual(float(js["stepMinute"]), 120.0)
        self.assertEqual(len(js["pace"]), 3)
        self.assertGreaterEqual(len(js["coordinate"]), 400)
        self.assertEqual(js["coordinate"][0]["ac"], "30.000000")
        self.assertEqual(js["coordinate"][0]["d"], "0.000000")
        # coordinates must be in the east stadium, not the west building area
        lats = [float(p["a"]) for p in js["coordinate"]]
        lons = [float(p["o"]) for p in js["coordinate"]]
        self.assertTrue(30.303 <= min(lats) <= max(lats) <= 30.308)
        self.assertTrue(120.081 <= min(lons) <= max(lons) <= 120.086)

    def test_seed_is_deterministic_and_unique(self):
        a = F.generate_record("sport-test-0002", "2026-12-20 16:53:24",
                              seed=123, xh="xh", phone_version="pv")
        b = F.generate_record("sport-test-0002", "2026-12-20 16:53:24",
                              seed=123, xh="xh", phone_version="pv")
        c = F.generate_record("sport-test-0002", "2026-12-20 16:53:24",
                              seed=124, xh="xh", phone_version="pv")
        self.assertEqual(a["coordinate"], b["coordinate"])
        self.assertNotEqual(a["coordinate"], c["coordinate"])


class LoginParseTests(unittest.TestCase):
    def test_parse_formats(self):
        variants = [
            FAKE_TOKEN,
            "jwtToken = '" + FAKE_TOKEN + "'",
            "jwtToken: '" + FAKE_TOKEN + "'",
            "window.app.getUserName('3270000001','" + FAKE_TOKEN + "')",
            "getUserName(3270000001," + FAKE_TOKEN + ")",
        ]
        for blob in variants:
            xh, token, secret, exp = L.parse_login_blob(blob, "3270000001")
            self.assertEqual(xh, "3270000001")
            self.assertEqual(token, ".".join(FAKE_TOKEN.split(".")[:-2]))
            self.assertTrue(secret.startswith("AAAA"))
            self.assertEqual(exp, "1799500000000")

    def test_config_corrupt_is_backed_up(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text("{broken", encoding="utf-8")
            with self.assertRaises(SystemExit):
                L.update_config(p, "xh", "tok", "sec", "123")
            backups = list(Path(d).glob("config.json.corrupt-*"))
            self.assertEqual(len(backups), 1)
            self.assertFalse(p.exists())

    def test_config_write_mode_0600_and_preserves_fields(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"xh": "old", "tableName": "202601", "phone_version": "pv"}),
                         encoding="utf-8")
            L.update_config(p, "new", "tok", "sec", "123")
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(data["xh"], "new")
            self.assertEqual(data["tableName"], "202601")
            self.assertEqual(data["phone_version"], "pv")
            if os.name == "posix":
                self.assertEqual(p.stat().st_mode & 0o777, 0o600)


class SubmitExitCodeTests(unittest.TestCase):
    def _run_submit(self, response):
        cfg = {"token": "t", "secret": "s", "xh": "3270000001",
               "phone_version": "pv", "athlete_name": "A", "imei": "imei",
               "tableName": "202601"}
        with tempfile.TemporaryDirectory() as d, \
             patch.object(zdty, "load_config", return_value=cfg), \
             patch.object(zdty, "find_begin", return_value="2026-12-20 16:53:24"), \
             patch.object(zdty, "RECORDS", Path(d)), \
             patch.object(zdty.S, "configure"), \
             patch.object(zdty.S, "submit_savesports", return_value=response):
            return zdty.main(["submit", "sport-test-0003"])

    def test_success_returns_zero(self):
        body = b'{"code":200,"data":{"checkStatus":"0"},"message":"OK"}'
        self.assertEqual(self._run_submit(("[200]", body)), 0)

    def test_api_error_returns_nonzero(self):
        body = b'{"code":2001,"message":"login expired"}'
        self.assertEqual(self._run_submit(("[200]", body)), 1)

    def test_transport_error_returns_nonzero(self):
        self.assertEqual(self._run_submit(("[000]", b"")), 1)


class HttpTransportTests(unittest.TestCase):
    def test_network_error_returns_000(self):
        with patch.object(S.urllib.request, "urlopen", side_effect=OSError("offline")):
            code, body = S._http_request("http://example.invalid")
        self.assertEqual(code, "[000]")
        self.assertIn(b"offline", body)


if __name__ == "__main__":
    unittest.main()
