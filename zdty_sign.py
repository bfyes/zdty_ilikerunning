#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""浙大体艺请求签名与提交（本地独立版，不依赖已安装 App）。

只使用:
  - Python 3
  - pycryptodome / unicorn / pyelftools
  - 本目录 cgapi/emulate_cgapi.py + libAMapSDK_Location_v6_6_0.so
  - config.json 中的 token/secret

用法（由 zdty_fabricate.py 调用，也可直接测）:
  python3 zdty_sign.py --config config.json --get '/api/l/v7/sportlist?type=1&xh=<学号>&tableName=202601'
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl

from Crypto.Cipher import AES

HERE = Path(__file__).resolve().parent
EMU_DIR = HERE / "cgapi"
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


def configure(secret: str, token: str, emu_dir: Path | str | None = None, imei: str = ""):
    """Set AuthModel.secret / cgAuthorization token and derive the signing seed."""
    global SECRET, SEED, TOKEN, EMU_DIR, IMEI
    if not secret or not token:
        raise ValueError("secret/token required")
    SECRET = secret.strip()
    TOKEN = token.strip()
    if imei:
        IMEI = imei.strip()
    raw = base64.b64decode(SECRET)
    SEED = AES.new(FIXED_AES_KEY, AES.MODE_CBC, raw[4:20]).decrypt(raw[20:]).decode()
    if emu_dir is not None:
        EMU_DIR = Path(emu_dir)


def emu_sign(canon_input: str, ms: int):
    """Return (sign, timestamp) using bundled Uni­corn ARM emulator.

    The emulator is only used for the timestamp/digest prefix; for large
    jsonsports we use pure-Python signing in submit_savesports().
    """
    if not SECRET:
        raise RuntimeError("call configure() first")
    emu_dir = Path(EMU_DIR)
    emu_dir.mkdir(parents=True, exist_ok=True)
    (emu_dir / "s.txt").write_text(SECRET)
    (emu_dir / "i.txt").write_text(canon_input)
    r = subprocess.run(
        [sys.executable, "emulate_cgapi.py", "--secret-file", "s.txt",
         "--input-file", "i.txt", "--chrono-ms", str(ms)],
        cwd=str(emu_dir), capture_output=True, text=True, timeout=180,
    )
    out = r.stdout
    md = re.search(r"PICOSHA_DIGEST\s+([0-9a-fA-F]{64})", out)
    mt = re.search(r"TSCAND\s+(\d+)", out)
    if not md or not mt:
        raise RuntimeError("emulator failed: " + (out + r.stderr)[-500:])
    lst = list(md.group(1))
    for p, c in zip([12, 28, 36, 38, 58], "199st"):
        lst.insert(p, c)
    return "".join(lst), int(mt.group(1))


def client_hdr(ms: int):
    pt = json.dumps({"heap": "0", "b": "0", "s": "0", "root": "0", "t": str(ms)},
                    separators=(",", ":")).encode()
    pad = 16 - len(pt) % 16
    pt += bytes([pad]) * pad
    return base64.b64encode(AES.new(SECRET[:16].encode(), AES.MODE_ECB).encrypt(pt)).decode()


def make_headers(canon_input: str, ms: int):
    """headers for small GET requests (emulator can handle the canonical)."""
    sign, timestamp = emu_sign(canon_input, ms)
    return {
        "Accept": "*/*", "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "zh-Hans-CN;q=1, en-CN;q=0.9",
        "app-key": APP_KEY, "cgAuthorization": TOKEN, "imei": IMEI,
        "User-Agent": USER_AGENT,
        "v1": hashlib.md5(str(ms).encode()).hexdigest(),
        "client": client_hdr(ms), "sign": sign, "timestamp": str(timestamp),
    }


def pure_sign(canonical: str, ms: int) -> str:
    """Pure-Python SHA256 sign used for large jsonsports payloads."""
    if not SEED:
        raise RuntimeError("call configure() first")
    msg = SEED.encode() + canonical.encode() + struct.pack(">Q", ms) + SEED[::-1].encode()
    h = hashlib.sha256(msg).hexdigest()
    lst = list(h)
    for p, c in zip([12, 28, 36, 38, 58], "199st"):
        lst.insert(p, c)
    return "".join(lst)


def signed_get(path_query: str, timeout=30):
    """Small GET helper for checking token / reading records."""
    path, _, q = path_query.partition("?")
    pairs = parse_qsl(q, keep_blank_values=True)
    can = path + "".join(k + v for k, v in sorted(pairs))
    inp = path + "?" + "".join(k + v for k, v in sorted(pairs))
    ms = int(time.time() * 1000)
    h = make_headers(inp, ms)
    args = ["curl", "-sS", "-m", str(timeout), "-D", "/tmp/zdty_sign_hdr.txt",
            "-o", "/tmp/zdty_sign_resp.bin", "-w", "[%{http_code}]", BASE + path_query]
    for k, v in h.items():
        args += ["-H", f"{k}: {v}"]
    out_path = "/tmp/zdty_sign_resp.bin"
    try:
        os.unlink(out_path)
    except FileNotFoundError:
        pass
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout + 10)
    body = open(out_path, "rb").read() if os.path.exists(out_path) else b""
    return r.stdout, body


def submit_savesports(js: dict, timeout=40):
    """Encrypt jsonsports and POST /api/l/v7/savesports; returns (http, body)."""
    raw = json.dumps(js, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    key = SECRET[:16].encode()
    pad = 16 - len(raw) % 16
    pt = raw + bytes([pad]) * pad
    b64 = base64.b64encode(AES.new(key, AES.MODE_ECB).encrypt(pt)).decode()
    from urllib.parse import urlencode
    venc = urlencode({"jsonsports": b64})
    canonical = "/api/l/v7/savesports" + "jsonsports" + b64.replace("+", " ")
    ms = int(time.time() * 1000)
    _, tsv = emu_sign("/api", ms)  # timestamp only; sign below is pure Python
    sign = pure_sign(canonical, ms)
    hdr = {
        "Accept": "*/*", "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "zh-Hans-CN;q=1, en-CN;q=0.9",
        "app-key": APP_KEY, "cgAuthorization": TOKEN, "imei": IMEI,
        "User-Agent": USER_AGENT,
        "v1": hashlib.md5(str(ms).encode()).hexdigest(),
        "client": client_hdr(ms), "sign": sign, "timestamp": str(tsv),
    }
    args = ["curl", "-sS", "-m", str(timeout), "-X", "POST", BASE + "/api/l/v7/savesports",
            "-D", "/tmp/zdty_submit_hdr.txt", "-o", "/tmp/zdty_submit_resp.bin",
            "-w", "[%{http_code}]"]
    for k, v in hdr.items():
        args += ["-H", f"{k}: {v}"]
    args += ["-H", "Content-Type: application/x-www-form-urlencoded", "--data-binary", venc]
    try:
        os.unlink("/tmp/zdty_submit_resp.bin")
    except FileNotFoundError:
        pass
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout + 10)
    body = open("/tmp/zdty_submit_resp.bin", "rb").read() if os.path.exists("/tmp/zdty_submit_resp.bin") else b""
    return r.stdout, body


def load_config(path: str | Path):
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    configure(cfg["secret"], cfg["token"], imei=cfg.get("imei", ""))
    return cfg


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--get", default=None, help="signed GET path_query for testing")
    a = ap.parse_args()
    load_config(a.config)
    if a.get:
        code, body = signed_get(a.get)
        print(code, body.decode("utf-8", "replace"))
