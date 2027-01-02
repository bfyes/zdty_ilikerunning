#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Interactive English CLI for ZJU sports records."""
from __future__ import annotations

import collections
import json
import statistics
import sys
import uuid
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import zdty
import generate as F
import sign as S

RECORDS = HERE / "records"


def ask(prompt: str, default: str = "") -> str | None:
    try:
        value = input(prompt).strip()
    except EOFError:
        return None
    return value or default


def fetch_records(kind: int = 1):
    cfg = zdty.load_config()
    if not (cfg.get("token") and cfg.get("secret") and cfg.get("xh")):
        print("Login required. Choose option 1 first.")
        return None
    S.configure(cfg["secret"], cfg["token"], imei=cfg.get("imei", ""))
    if kind == 1:
        term = zdty.table_name(cfg)
        path = f"/api/l/v7/sportlist?type=1&xh={cfg['xh']}&tableName={term}"
    else:
        path = f"/api/l/v7/sportlist?type=0&xh={cfg['xh']}"
    code, body = S.signed_get(path)
    try:
        data = json.loads(body)
    except Exception:
        print("Server response error:", body[:200])
        return None
    if code != "[200]" or data.get("code") != 200:
        print("Server error:", code, "code=", data.get("code"), data.get("message", ""))
        if data.get("code") == 2001:
            print("Session expired. Choose option 1 to login again.")
        return None
    return data.get("data") or []


def status_counts(items):
    return collections.Counter(str(x.get("checkStatus")) for x in items)


def summarize(items):
    counts = status_counts(items)
    print("Records:", len(items))
    print("Passed:", counts.get("1", 0), "Pending:", counts.get("0", 0),
          "Over daily limit:", counts.get("-1", 0), "Data anomaly:", counts.get("-2", 0))
    rows = [x for x in items if float(x.get("stepCount") or 0) > 0 and float(x.get("stepMinute") or 0) > 0]
    if rows:
        steps = [float(x["stepCount"]) for x in rows]
        cadence = [float(x["stepMinute"]) for x in rows]
        print("Average steps:", round(statistics.mean(steps), 1), "Median steps:", statistics.median(steps))
        print("Average cadence:", round(statistics.mean(cadence), 2), "Median cadence:", round(statistics.median(cadence), 2))
    else:
        print("Average steps: 0")
        print("Average cadence: 0")


def print_record(x):
    print(
        f"{x.get('id')} | {x.get('beginTime')} | status={x.get('checkStatus')} | "
        f"steps={x.get('stepCount')} | cadence={x.get('stepMinute')} | "
        f"km={x.get('odometer')} | pace={x.get('avgPace')} | {x.get('tip', '')}"
    )


def cmd_login():
    print("Opening ZJU CAS login...")
    zdty.main(["login"])


def cmd_status():
    zdty.main(["check"])


def cmd_stats():
    items = fetch_records(1)
    if items is not None:
        summarize(items)


def cmd_list():
    items = fetch_records(1)
    if items is not None:
        for x in sorted(items, key=lambda x: x.get("beginTime") or ""):
            print_record(x)


def cmd_history():
    items = fetch_records(0)
    if items is not None:
        for x in sorted(items, key=lambda x: x.get("beginTime") or ""):
            print_record(x)


def cmd_range():
    start = ask("Start date (YYYY-MM-DD): ")
    end = ask("End date (YYYY-MM-DD): ")
    if not start or not end:
        print("Cancelled.")
        return
    try:
        datetime.strptime(start, "%Y-%m-%d")
        datetime.strptime(end, "%Y-%m-%d")
    except ValueError:
        print("Use YYYY-MM-DD dates.")
        return
    cur = fetch_records(1)
    hist = fetch_records(0)
    merged = {}
    for items in (cur, hist):
        if items:
            for x in items:
                merged[(x.get("id"), x.get("sportId"))] = x
    selected = [
        x for x in merged.values()
        if start <= (x.get("beginTime") or "")[:10] <= end
    ]
    selected.sort(key=lambda x: x.get("beginTime") or "")
    summarize(selected)
    for x in selected:
        print_record(x)


def cmd_submit_existing():
    sid = ask("sportId: ")
    if not sid:
        print("Cancelled.")
        return
    zdty.main(["submit", sid])


def cmd_submit_new():
    sid = ask("sportId: ")
    if not sid:
        print("Cancelled.")
        return
    begin = ask("beginTime (YYYY-MM-DD HH:MM:SS): ")
    if not begin:
        print("Cancelled.")
        return
    zdty.main(["submit", sid, begin])


def cmd_preview():
    sid = ask("sportId (optional): ")
    if not sid:
        zdty.main(["show"])
        return
    begin = ask("beginTime (optional, YYYY-MM-DD HH:MM:SS): ")
    args = ["show", sid]
    if begin:
        args.append(begin)
    zdty.main(args)


def cmd_claim():
    cfg = zdty.load_config()
    if not (cfg.get("token") and cfg.get("secret") and cfg.get("xh")):
        print("Login required. Choose option 1 first.")
        return
    S.configure(cfg["secret"], cfg["token"], imei=cfg.get("imei", ""))
    code, body = S.signed_get("/api/l/v7/sportsId?")
    try:
        data = json.loads(body)
    except Exception:
        print("Server response error:", body[:200])
        return
    if code != "[200]" or data.get("code") != 200:
        print("Claim error:", code, "code=", data.get("code"), data.get("message", ""))
        return
    data_value = data.get("data")
    sid = data_value.get("sportId") if isinstance(data_value, dict) else data_value
    issued = datetime.now(F.TZ).strftime("%Y-%m-%d %H:%M:%S")
    RECORDS.mkdir(exist_ok=True)
    (RECORDS / "last_issued.json").write_text(
        json.dumps({"sportId": sid, "issued_at": issued}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("New sportId:", sid)
    print("Issued at:", issued)
    print("Saved to records/last_issued.json")
    print("Submit after the exercise duration ends.")


def cmd_random_id():
    print("Local preview sportId:", uuid.uuid4())


def show_menu():
    print()
    print("=" * 52)
    print("ZJU Sports Interactive CLI")
    print("=" * 52)
    print("1. Login with ZJU CAS")
    print("2. Check session")
    print("3. Show current term summary")
    print("4. List current term records")
    print("5. List history records")
    print("6. Show averages for a date range")
    print("7. Submit an existing sportId")
    print("8. Submit a sportId with beginTime")
    print("9. Preview a local record")
    print("10. Claim a new sportId")
    print("11. Generate a local preview UUID")
    print("0. Quit")


def main():
    actions = {
        "1": cmd_login,
        "2": cmd_status,
        "3": cmd_stats,
        "4": cmd_list,
        "5": cmd_history,
        "6": cmd_range,
        "7": cmd_submit_existing,
        "8": cmd_submit_new,
        "9": cmd_preview,
        "10": cmd_claim,
        "11": cmd_random_id,
    }
    while True:
        show_menu()
        choice = ask("Select an option: ")
        if choice is None or choice in ("0", "q", "quit", "exit"):
            print("Bye.")
            return 0
        action = actions.get(choice)
        if action is None:
            print("Unknown option.")
            continue
        try:
            action()
        except SystemExit as e:
            if e.code not in (None, 0):
                print(e)
        except Exception as e:
            print("Error:", e)


if __name__ == "__main__":
    sys.exit(main())
