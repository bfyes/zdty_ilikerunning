#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline tests with synthetic data."""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import zdty
import generate as F
import login as L
import sign as S


FAKE_XH = "3270000001"
FAKE_TOKEN = (
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIzMjcwMDAwMDAxIn0.sig."
    "AAAANJT+3GLDX5H5U6bYC3KzSWsA9a9pINrxDtOsjLTWY7rS6ndkSOClNrM0FbJ5fzsOA==."
    "1799500000000"
)


class GenerateRecordTests(unittest.TestCase):
    def test_generated_record_is_self_consistent(self):
        js = F.generate_record(
            "sport-test-0001", "2026-12-20 16:53:24",
            xh=FAKE_XH, phone_version="TestDevice|6.0.3",
        )
        self.assertEqual(js["sportImages"], "")
        self.assertGreaterEqual(float(js["odometer"]), 3.00)
        self.assertLessEqual(float(js["odometer"]), 3.10)
        self.assertGreaterEqual(float(js["stepMinute"]), 125.0)
        self.assertLessEqual(float(js["stepMinute"]), 135.0)
        self.assertGreaterEqual(int(js["stepCount"]), 2700)
        self.assertEqual(len(js["pace"]), 3)
        self.assertGreaterEqual(len(js["coordinate"]), 400)
        self.assertEqual(js["coordinate"][0]["ac"], "30.000000")
        self.assertEqual(js["coordinate"][0]["d"], "0.000000")
        # East stadium coordinate bounds.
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
        self.assertEqual(a["stepCount"], b["stepCount"])
        self.assertNotEqual(a["stepCount"], c["stepCount"])


class LoginParseTests(unittest.TestCase):
    def test_parse_formats(self):
        variants = [
            FAKE_TOKEN,
            "jwtToken = '" + FAKE_TOKEN + "'",
            "jwtToken: '" + FAKE_TOKEN + "'",
            "window.app.getUserName('" + FAKE_XH + "','" + FAKE_TOKEN + "')",
            "getUserName(" + FAKE_XH + "," + FAKE_TOKEN + ")",
        ]
        for blob in variants:
            xh, token, secret, exp = L.parse_login_blob(blob, FAKE_XH)
            self.assertEqual(xh, FAKE_XH)
            self.assertEqual(token, ".".join(FAKE_TOKEN.split(".")[:-2]))
            self.assertTrue(secret.startswith("AAAA"))
            self.assertEqual(exp, "1799500000000")

    def test_config_corrupt_is_backed_up(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.json"
            p.write_text("{broken", encoding="utf-8")
            os.chmod(p, 0o644)
            with self.assertRaises(SystemExit):
                L.update_config(p, "xh", "tok", "sec", "123")
            backups = list(Path(d).glob("config.json.corrupt-*"))
            self.assertEqual(len(backups), 1)
            self.assertFalse(p.exists())
            if os.name == "posix":
                self.assertEqual(backups[0].stat().st_mode & 0o777, 0o600)
            # A second corrupt file in the same second gets its own backup name.
            p.write_text("{broken2", encoding="utf-8")
            with self.assertRaises(SystemExit):
                L.update_config(p, "xh2", "tok2", "sec2", "123")
            backups = list(Path(d).glob("config.json.corrupt-*"))
            self.assertEqual(len(backups), 2)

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
        cfg = {"token": "t", "secret": "s", "xh": FAKE_XH,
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


class PureTimestampTests(unittest.TestCase):
    VECTORS = {
        0: 0,
        1: 6238072747940578789,
        2: 15839785061582574730,
        3: 2185194620014831856,
        1000: 13948604908503886551,
        4294967295: 10030294862651378044,
        4294967296: 15573649723082471743,
        1700000000000: 1493082625297211257,
        1798727220187: 12524994549155723525,
        2944887746218: 9646836730970452583,
    }

    def test_vectors_match_native(self):
        for ms, expected in self.VECTORS.items():
            self.assertEqual(S.pure_timestamp(ms), expected, ms)

    def test_canonical_get(self):
        path, canonical = S.canonical_get(
            f"/api/l/v7/sportlist?type=1&xh={FAKE_XH}&tableName=202601"
        )
        self.assertEqual(path, "/api/l/v7/sportlist")
        self.assertEqual(
            canonical,
            f"/api/l/v7/sportlisttableName202601type1xh{FAKE_XH}",
        )

    def test_pure_sign_deterministic_and_layout(self):
        old_seed = S.SEED
        try:
            S.SEED = "0" * 32
            a = S.pure_sign("/api", 1798727220187)
            b = S.pure_sign("/api", 1798727220187)
            self.assertEqual(a, b)
            self.assertEqual(len(a), 69)
            self.assertEqual(a[12], "1")
            self.assertEqual(a[28], "9")
            self.assertEqual(a[36], "9")
            self.assertEqual(a[38], "s")
            self.assertEqual(a[58], "t")
        finally:
            S.SEED = old_seed


class NoEmulatorDependencyTests(unittest.TestCase):
    def test_runtime_module_has_no_emulator_symbols(self):
        src = (SCRIPTS / "sign.py").read_text(encoding="utf-8")
        self.assertIn("def pure_timestamp", src)
        for needle in ("emu_sign", "emulate_cgapi", "import unicorn", "pyelftools"):
            self.assertNotIn(needle, src)


class HttpTransportTests(unittest.TestCase):
    def test_network_error_returns_000(self):
        class BrokenOpener:
            def open(self, *args, **kwargs):
                raise OSError("offline")
        with patch.object(S.urllib.request, "build_opener", return_value=BrokenOpener()):
            code, body = S._http_request("http://example.invalid")
        self.assertEqual(code, "[000]")
        self.assertIn(b"offline", body)


class RedirectTests(unittest.TestCase):
    def test_cross_origin_redirect_is_blocked(self):
        hits = {"other": 0}

        class Other(BaseHTTPRequestHandler):
            def do_GET(self):
                hits["other"] += 1
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"other")
            def log_message(self, *args):
                pass

        other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
        other_port = other.server_address[1]

        class Origin(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{other_port}/")
                self.end_headers()
            def log_message(self, *args):
                pass

        origin = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
        t1 = threading.Thread(target=other.serve_forever, daemon=True)
        t2 = threading.Thread(target=origin.serve_forever, daemon=True)
        t1.start(); t2.start()
        try:
            code, body = S._http_request(
                f"http://127.0.0.1:{origin.server_address[1]}/",
                headers={"cgAuthorization": "Bearer TEST", "sign": "abc"},
                timeout=5,
            )
            self.assertEqual(code, "[302]")
            self.assertEqual(hits["other"], 0)
        finally:
            origin.shutdown(); other.shutdown()
            origin.server_close(); other.server_close()

    def test_same_origin_redirect_is_followed(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/start":
                    self.send_response(302)
                    self.send_header("Location", "/ok")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"ok")
            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
        try:
            code, body = S._http_request(f"http://127.0.0.1:{srv.server_address[1]}/start", timeout=5)
            self.assertEqual(code, "[200]")
            self.assertEqual(body, b"ok")
        finally:
            srv.shutdown(); srv.server_close()


if __name__ == "__main__":
    unittest.main()
