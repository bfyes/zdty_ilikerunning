#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Request signing and submission for ZJU sports records.

Uses Python 3, pycryptodome and token/secret from config.json.
Timestamp and sign use pure Python.

Usage:
  python3 scripts/sign.py --config config.json --get '/api/l/v7/sportlist?type=1&xh=<student_id>&tableName=202601'
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from Crypto.Cipher import AES

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://tyys.zju.edu.cn/cgapp-server"
APP_KEY = "azk3t4jrcfm5772t"
IMEI = ""
USER_AGENT = "ChingoItemZDTY/6.0.3(Linux;iPhone 27.2;iPhone iPhone14,3)"
FIXED_AES_KEY = bytes.fromhex(
    "ad8dad2869c5e017303e5f48858db3129bf4d07a47d85beaaaa9d26f436d232a"
)

SECRET = ""
SEED = ""
TOKEN = ""


def configure(secret: str, token: str, imei: str = ""):
    """Configure secret, token and device identity, then derive the signing seed."""
    global SECRET, SEED, TOKEN, IMEI
    if not secret or not token:
        raise ValueError("secret/token required")
    SECRET = secret.strip()
    TOKEN = token.strip()
    if imei:
        IMEI = imei.strip()
    raw = base64.b64decode(SECRET)
    SEED = AES.new(FIXED_AES_KEY, AES.MODE_CBC, raw[4:20]).decrypt(raw[20:]).decode()


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Keep redirects on the same scheme, host and port."""

    @staticmethod
    def _origin(url: str):
        u = urlsplit(url)
        port = u.port or (443 if u.scheme.lower() == "https" else 80)
        return (u.scheme.lower(), (u.hostname or "").lower(), port)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        if self._origin(req.full_url) != self._origin(target):
            raise urllib.error.HTTPError(req.full_url, code, "cross-origin redirect blocked", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, target)

MASK64 = (1 << 64) - 1


def pure_timestamp(ms: int) -> int:
    """Pure-Python equivalent of the native TSCAND timestamp.

    SplitMix64 finalizer applied to the millisecond value:
      z = ms
      z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9
      z = (z ^ (z >> 27)) * 0x94D049BB133111EB
      return z ^ (z >> 31)
    """
    z = int(ms) & MASK64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
    return z ^ (z >> 31)


def canonical_get(path_query: str) -> tuple[str, str]:
    """Return (path, canonical) for a GET path/query string.

    Canonical form: path + sorted key/value pairs.
    """
    path, _, q = path_query.partition("?")
    pairs = parse_qsl(q, keep_blank_values=True)
    return path, path + "".join(k + v for k, v in sorted(pairs))


def client_hdr(ms: int):
    pt = json.dumps({"heap": "0", "b": "0", "s": "0", "root": "0", "t": str(ms)},
                    separators=(",", ":")).encode()
    pad = 16 - len(pt) % 16
    pt += bytes([pad]) * pad
    return base64.b64encode(AES.new(SECRET[:16].encode(), AES.MODE_ECB).encrypt(pt)).decode()


def make_headers(canon_input: str, ms: int):
    """Signed headers for a canonical request string."""
    sign = pure_sign(canon_input, ms)
    timestamp = pure_timestamp(ms)
    return {
        "Accept": "*/*", "Accept-Encoding": "identity",
        "Accept-Language": "zh-Hans-CN;q=1, en-CN;q=0.9",
        "app-key": APP_KEY, "cgAuthorization": TOKEN, "imei": IMEI,
        "User-Agent": USER_AGENT,
        "v1": hashlib.md5(str(ms).encode()).hexdigest(),
        "client": client_hdr(ms), "sign": sign, "timestamp": str(timestamp),
    }


def pure_sign(canonical: str, ms: int) -> str:
    """Pure-Python SHA256 sign for payloads."""
    if not SEED:
        raise RuntimeError("call configure() first")
    msg = SEED.encode() + canonical.encode() + struct.pack(">Q", ms) + SEED[::-1].encode()
    h = hashlib.sha256(msg).hexdigest()
    lst = list(h)
    for p, c in zip([12, 28, 36, 38, 58], "199st"):
        lst.insert(p, c)
    return "".join(lst)


def _http_request(url: str, *, method: str = "GET", headers: dict | None = None,
                  data: bytes | None = None, timeout: int = 30):
    """Send an HTTP request and return ([status], body)."""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    opener = urllib.request.build_opener(_SameOriginRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            return f"[{resp.status}]", resp.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return f"[{e.code}]", body
    except Exception as e:
        return "[000]", str(e).encode("utf-8", "replace")


def signed_get(path_query: str, timeout=30):
    """Send a signed GET and return ([http_status], body)."""
    _, canonical = canonical_get(path_query)
    ms = int(time.time() * 1000)
    h = make_headers(canonical, ms)
    return _http_request(BASE + path_query, headers=h, timeout=timeout)


def submit_savesports(js: dict, timeout=40):
    """Encrypt jsonsports, POST to savesports and return ([http_status], body)."""
    raw = json.dumps(js, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    key = SECRET[:16].encode()
    pad = 16 - len(raw) % 16
    pt = raw + bytes([pad]) * pad
    b64 = base64.b64encode(AES.new(key, AES.MODE_ECB).encrypt(pt)).decode()
    venc = urlencode({"jsonsports": b64})
    canonical = "/api/l/v7/savesports" + "jsonsports" + b64.replace("+", " ")
    ms = int(time.time() * 1000)
    tsv = pure_timestamp(ms)
    sign = pure_sign(canonical, ms)
    hdr = {
        "Accept": "*/*", "Accept-Encoding": "identity",
        "Accept-Language": "zh-Hans-CN;q=1, en-CN;q=0.9",
        "app-key": APP_KEY, "cgAuthorization": TOKEN, "imei": IMEI,
        "User-Agent": USER_AGENT,
        "v1": hashlib.md5(str(ms).encode()).hexdigest(),
        "client": client_hdr(ms), "sign": sign, "timestamp": str(tsv),
        "Content-Type": "application/x-www-form-urlencoded",
    }
    return _http_request(BASE + "/api/l/v7/savesports", method="POST", headers=hdr,
                         data=venc.encode("ascii"), timeout=timeout)


def load_config(path: str | Path):
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    configure(cfg["secret"], cfg["token"], imei=cfg.get("imei", ""))
    return cfg


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--get", default=None, help="signed GET path_query for testing")
    a = ap.parse_args()
    load_config(a.config)
    if a.get:
        code, body = signed_get(a.get)
        print(code, body.decode("utf-8", "replace"))
