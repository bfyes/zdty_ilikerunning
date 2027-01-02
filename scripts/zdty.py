#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Command-line entry point for login, preview and submission.

Usage:
  python3 scripts/zdty.py login [--manual]
  python3 scripts/zdty.py check
  python3 scripts/zdty.py show [sportId] [beginTime]
  python3 scripts/zdty.py submit <sportId> [beginTime]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import generate as F
import login as L
import sign as S

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config.json"
RECORDS = ROOT / "records"


def load_config():
    if not CONFIG.exists():
        return {}
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        return data
    except Exception as e:
        backup = CONFIG.with_name(CONFIG.name + ".corrupt-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8])
        try:
            os.replace(CONFIG, backup)
            try:
                os.chmod(backup, 0o600)
            except OSError:
                pass
        except OSError:
            backup = None
        raise SystemExit(f"Config parse error ({e}); backup saved to {backup}")


def save_config(cfg):
    fd, tmp = tempfile.mkstemp(dir=str(CONFIG.parent), prefix=CONFIG.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, CONFIG)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def ensure_profile(cfg):
    """Fill blank device fields with stable defaults."""
    changed = False
    if not cfg.get("phone_version"):
        cfg["phone_version"] = "iPhone14,3,27.2,00000000-0000-0000-0000-000000000000|6.0.3"
        changed = True
    if not cfg.get("imei"):
        import hashlib
        seed = (cfg.get("xh") or "zdty") + "|imei"
        h = hashlib.sha1(seed.encode()).hexdigest().upper()
        cfg["imei"] = f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"
        changed = True
    if changed:
        save_config(cfg)
    return cfg


def api_call(cfg, path_query):
    S.configure(cfg["secret"], cfg["token"], imei=cfg.get("imei", ""))
    code, body = S.signed_get(path_query)
    try:
        return json.loads(body)
    except Exception:
        raise SystemExit(f"Server response error: {body[:200]!r}")


def table_name(cfg):
    t = cfg.get("tableName") or cfg.get("term")
    if not t:
        raise SystemExit("Add tableName to config.json (current term, e.g. 202601)")
    return str(t)


def current_records(cfg):
    d = api_call(cfg, f"/api/l/v7/sportlist?type=1&xh={cfg['xh']}&tableName={table_name(cfg)}")
    if d.get("code") != 200:
        raise SystemExit(f"Query error: code={d.get('code')} {d.get('message','')}")
    return d.get("data") or []


def find_begin(sport_id):
    cfg = load_config()
    if not (cfg.get("token") and cfg.get("secret") and cfg.get("xh")):
        return None
    try:
        for x in current_records(cfg):
            if x.get("sportId") == sport_id:
                return x.get("beginTime")
    except SystemExit:
        pass
    return None


def parse_begin(value):
    if value:
        return F.parse_time(value)
    return datetime.now(F.TZ) - timedelta(minutes=23)


def cmd_login(args):
    login_args = ["--config", str(CONFIG)]
    if args.manual:
        login_args.append("--manual")
    rc = L.main(login_args)
    if rc == 0:
        ensure_profile(load_config())
        print("Next: python3 scripts/zdty.py submit <sportId>")
    return rc


def cmd_check(_args):
    cfg = load_config()
    if not (cfg.get("token") and cfg.get("secret")):
        print("Run python3 scripts/zdty.py login first.")
        return 1
    ensure_profile(cfg)
    d = api_call(cfg, f"/api/l/v7/sportlist?type=1&xh={cfg['xh']}&tableName={table_name(cfg)}")
    print("Login state:", "valid" if d.get("code") == 200 else "expired", "code=", d.get("code"), d.get("message", ""))
    if d.get("code") == 200:
        items = d.get("data") or []
        import collections
        print("Term records:", len(items), dict(collections.Counter(x.get("checkStatus") for x in items)))
    return 0 if d.get("code") == 200 else 1


def _make(sport_id, begin, cfg):
    cfg = ensure_profile(cfg)
    if not cfg.get("xh"):
        raise SystemExit("Run python3 scripts/zdty.py login to fill xh")
    return F.generate_record(
        sport_id, begin,
        athlete_name=cfg.get("athlete_name", ""),
        xh=cfg.get("xh"), phone_version=cfg.get("phone_version"),
    )


def _print_summary(js):
    print("sportId=%s %s -> %s  %skm  steps %s  cadence %s  pace %s" % (
        js["sportId"], js["beginTime"], js["endTime"], js["odometer"],
        js["stepCount"], js["stepMinute"], js["avgPace"]))


def cmd_show(args):
    sid = args.sport_id or str(uuid.uuid4())
    begin = parse_begin(args.begin or find_begin(sid))
    cfg = load_config()
    if not cfg:
        cfg = {"xh": "", "phone_version": "", "athlete_name": "", "imei": ""}
    js = _make(sid, begin, cfg)
    RECORDS.mkdir(exist_ok=True)
    out = RECORDS / f"{sid}.json"
    out.write_text(json.dumps(js, ensure_ascii=False, indent=1), encoding="utf-8")
    _print_summary(js)
    print("Preview saved:", out)
    return 0


def cmd_submit(args):
    cfg = load_config()
    need = ["token", "secret", "xh"]
    if any(not cfg.get(k) for k in need):
        print("Run python3 scripts/zdty.py login first.")
        return 1
    begin_s = args.begin or find_begin(args.sport_id)
    if not begin_s:
        raise SystemExit("Provide beginTime: python3 scripts/zdty.py submit <sportId> \"YYYY-MM-DD HH:MM:SS\"")
    js = _make(args.sport_id, parse_begin(begin_s), cfg)
    S.configure(cfg["secret"], cfg["token"], imei=cfg.get("imei", ""))
    code, body = S.submit_savesports(js)
    RECORDS.mkdir(exist_ok=True)
    (RECORDS / f"{args.sport_id}.json").write_text(json.dumps(js, ensure_ascii=False, indent=1), encoding="utf-8")
    _print_summary(js)
    print("Submit result:", code, body[:500].decode("utf-8", "replace"))
    try:
        parsed = json.loads(body)
        ok = code == "[200]" and parsed.get("code") == 200
    except Exception:
        ok = False
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="ZJU sports record CLI")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("login", help="Open ZJU CAS login and save the session")
    p.add_argument("--manual", action="store_true", help="Use the system browser and paste the token manually")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("check", help="Check login state and term record counts")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("show", help="Generate a local preview")
    p.add_argument("sport_id", nargs="?")
    p.add_argument("begin", nargs="?")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("submit", help="Overwrite an existing sportId with automatic beginTime lookup")
    p.add_argument("sport_id")
    p.add_argument("begin", nargs="?")
    p.set_defaults(func=cmd_submit)

    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
