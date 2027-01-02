#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Open ZJU CAS in a browser and save the login token to config.json.

Playwright mode:
  python3 scripts/login.py --config config.json

Manual mode:
  python3 scripts/login.py --config config.json --manual

The browser handles the CAS page and credentials. After login the script
extracts the token and writes config.json.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import tempfile
import time
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAS_URL = (
    "https://zjuam.zju.edu.cn/cas/login"
    "?service=http://www.tyys.zju.edu.cn/cgapp-server/cas/appLogin"
)
DEFAULT_CONFIG = ROOT / "config.json"


def parse_login_blob(blob: str, current_xh: str | None = None):
    """Parse (xh, token, secret, exp) from login page HTML or token text."""
    blob = blob.strip()
    token = None
    user = None
    m = re.search(r"jwtToken['\"]?\s*[:=]\s*['\"]([^'\"]+)['\"]", blob)
    if m:
        token = m.group(1)
    if not token:
        m = re.search(r"getUserName\(\s*['\"]?([^,'\"\s\)]+)['\"]?\s*,\s*['\"]?([^'\"\s\)]+)['\"]?\s*\)", blob)
        if m:
            user, token = m.group(1), m.group(2)
    if not token:
        # Raw JWT token: header.payload.sig + secret + timestamp
        cand = blob.strip()
        if cand.count(".") >= 4 and cand.rsplit(".", 1)[-1].isdigit() and cand.split(".")[-2].startswith("AAAA"):
            token = cand
    if not token:
        raise ValueError("jwtToken / getUserName data required")
    parts = token.split(".")
    if len(parts) < 5 or not parts[-1].isdigit():
        raise ValueError("Token format: 5 segments (JWT.secret.timestamp)")
    cg = ".".join(parts[:-2])
    secret = parts[-2]
    exp = parts[-1]
    if not secret.startswith("AAAA"):
        raise ValueError("Secret prefix: AAAA; copy the full value")
    if not user:
        m = re.search(r"['\"]username['\"]\s*:\s*['\"]([^'\"]+)['\"]", blob)
        user = m.group(1) if m else None
    if not user:
        try:
            payload = cg.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            user = json.loads(base64.urlsafe_b64decode(payload)).get("sub")
        except Exception:
            pass
    user = user or current_xh or ""
    return user, cg, secret, exp


def _load_existing_config(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            raw = None
        if not isinstance(raw, dict):
            raise ValueError("not a JSON object")
        return raw
    except Exception as e:
        backup = path.with_name(path.name + ".corrupt-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8])
        try:
            os.replace(path, backup)
            try:
                os.chmod(backup, 0o600)
            except OSError:
                pass
        except Exception:
            backup = None
        raise SystemExit(f"Config parse error ({e}); backup saved to {backup}")


def _write_config_atomic(path: Path, cfg: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def update_config(path: Path, xh: str, token: str, secret: str, exp: str):
    cfg = _load_existing_config(path)
    cfg.update({
        "token": token,
        "secret": secret,
        "xh": xh or cfg.get("xh", ""),
        "exp": exp,
        "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    cfg.setdefault("phone_version", "")
    cfg.setdefault("athlete_name", "")
    _write_config_atomic(path, cfg)
    print("Saved", path)


def _manual(config: Path, current_xh: str | None):
    print("Opening ZJU CAS in the system browser...")
    try:
        webbrowser.open(CAS_URL, new=1)
    except Exception as e:
        print("Browser launch error:", e)
    print("\nComplete the ZJU login. After success the page will redirect to cgapp-server/cas/appLogin.")
    print("Press Ctrl+U (Windows) or Cmd+Option+U (Mac) to view the page source.")
    print("Copy the full line containing jwtToken or getUserName, paste it below and press Enter:\n")
    blob = sys.stdin.read()
    xh, token, secret, exp = parse_login_blob(blob, current_xh)
    update_config(config, xh, token, secret, exp)
    print("Login credentials saved")


def _playwright(config: Path, current_xh: str | None, timeout: int) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print("Playwright required:", e)
        print("Install: python3 -m pip install -r requirements.txt")
        print("Manual mode: python3 scripts/login.py --manual")
        return 2

    state = {"result": None, "closed": False, "debug": False}

    def try_body(blob: str, tag: str = ""):
        if state["result"] or not blob:
            return
        try:
            state["result"] = parse_login_blob(blob, current_xh)
            print("Login credentials captured:", tag, flush=True)
        except Exception:
            if "jwtToken" in blob or "getUserName" in blob:
                state["debug"] = True
                print("jwtToken/getUserName found; token shape mismatch:", tag, "len=", len(blob), flush=True)

    def attach(page):
        def on_response(resp):
            try:
                url = resp.url
                if "appLogin" in url or "tyys.zju.edu.cn" in url or "zjuam" in url:
                    if resp.request.resource_type in ("document", "xhr", "fetch"):
                        body = resp.text()
                        try_body(body, f"response {resp.status} {url[:80]}")
            except Exception:
                pass
        def on_close(_):
            print("Page closed", flush=True)
        page.on("response", on_response)
        page.on("close", on_close)

    with sync_playwright() as p:
        browser = None
        last_err = None
        for kwargs in ({"channel": "chrome"}, {}, {"channel": "msedge"}):
            try:
                browser = p.chromium.launch(headless=False, args=["--start-maximized"], **kwargs)
                print("Browser started:", kwargs.get("channel", "chromium"), flush=True)
                break
            except Exception as e:
                last_err = e
        if browser is None:
            print("Browser launch error:", last_err)
            return 2
        ctx = browser.new_context(viewport=None)
        ctx.on("page", attach)
        page = ctx.new_page()
        attach(page)
        # Wait for navigation commit so slow ZJU assets can finish loading.
        try:
            page.goto(CAS_URL, wait_until="commit", timeout=30000)
        except Exception as e:
            print("Navigation commit timeout; waiting for login:", e, flush=True)
        print("CAS page opened. Complete the ZJU login (student ID, password, code); the script will capture the token automatically...", flush=True)
        deadline = time.time() + timeout
        while time.time() < deadline and not state["result"]:
            pages = [pg for pg in ctx.pages if not pg.is_closed()]
            if not pages:
                print("Browser pages closed; capture stopped", flush=True)
                break
            for pg in pages:
                try:
                    html = pg.content()
                    try_body(html, "page.content " + pg.url[:80])
                    if not state["result"]:
                        v = pg.evaluate("window.__zdty_login || null")
                        if v and v.get("token"):
                            try_body(v["token"], "window var")
                except Exception:
                    pass
            time.sleep(0.8)
        try:
            browser.close()
        except Exception:
            pass
        if not state["result"]:
            print("Login capture result: empty (browser closed or timeout)")
            return 3
        xh, token, secret, exp = state["result"]
        update_config(config, xh, token, secret, exp)
        print("Login succeeded; saved to", config)
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="ZJU CAS browser login helper (CLI)")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--manual", action="store_true", help="Use the system browser and paste the token manually")
    ap.add_argument("--token-string", default=None, help="Parse a jwtToken string or token HTML, save it and exit")
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args(argv)
    config = Path(a.config)
    current_xh = None
    if config.exists():
        current_xh = _load_existing_config(config).get("xh")
    if a.token_string is not None:
        xh, token, secret, exp = parse_login_blob(a.token_string, current_xh)
        update_config(config, xh, token, secret, exp)
        print("Token parsed and saved")
        return 0
    if a.manual:
        _manual(config, current_xh)
        return 0
    return _playwright(config, current_xh, a.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
