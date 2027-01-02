#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ZJU sports record generator (ChingoItemZDTY 6.0.3).

Generates a self-consistent jsonsports payload for an existing sportId.
Route: east stadium, WGS84 to GCJ02. Seed controls start point, direction,
scale, distance and pace.

Generate a local payload:
  python3 scripts/generate.py --sport-id UUID --begin "2026-11-12 15:09:26" --out record.json

Submit and overwrite the record:
  python3 scripts/generate.py --config config.json --sport-id UUID --begin "2026-11-12 15:09:26" --submit
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import importlib.util
import json
import math
import random
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
XH = ""
PHONE_VERSION = ""
ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = str(Path(__file__).resolve().parent / "track.py")
# Approximate GCJ02 center of the east stadium for scaling and shifting.
GCJ_CENTER = (30.30523, 120.08330)
DIST_MIN_KM = 3.00
DIST_MAX_KM = 3.08
PACE_MIN_SEC = 432.0   # 7'12''/km
PACE_MAX_SEC = 460.0   # 7'40''/km
STEP_RATE_MEAN = 131.6  # steps per minute
STEP_RATE_SD = 2.5
STEP_RATE_MIN = 128.0
STEP_RATE_MAX = 134.0
STEP_COUNT_JITTER = 5  # extra steps per record
MEAN_POINT_JITTER_M = 0.35  # Extra Gaussian jitter in meters.
_SCRIPT_MODULE = None


# ---------- Coordinates ----------
_A = 6378245.0
_EE = 0.00669342162296594323


def _tlat(x, y):
    r = -100 + 2 * x + 3 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    r += (20 * math.sin(6 * x * math.pi) + 20 * math.sin(2 * x * math.pi)) * 2 / 3
    r += (20 * math.sin(y * math.pi) + 40 * math.sin(y / 3 * math.pi)) * 2 / 3
    r += (160 * math.sin(y / 12 * math.pi) + 320 * math.sin(y * math.pi / 30)) * 2 / 3
    return r


def _tlon(x, y):
    r = 300 + x + 2 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    r += (20 * math.sin(6 * x * math.pi) + 20 * math.sin(2 * x * math.pi)) * 2 / 3
    r += (20 * math.sin(x * math.pi) + 40 * math.sin(x / 3 * math.pi)) * 2 / 3
    r += (150 * math.sin(x / 12 * math.pi) + 300 * math.sin(x / 30 * math.pi)) * 2 / 3
    return r


def wgs84_to_gcj02(lat, lon):
    """Convert WGS84 to GCJ02 for the east stadium."""
    dlat = _tlat(lon - 105.0, lat - 35.0)
    dlon = _tlon(lon - 105.0, lat - 35.0)
    rad = math.radians(lat)
    es = math.sin(rad)
    magic = 1 - _EE * es * es
    sq = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sq) * math.pi)
    dlon = (dlon * 180.0) / (_A / sq * math.cos(rad) * math.pi)
    return lat + dlat, lon + dlon


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def fmt_pace(sec):
    sec = int(round(sec))
    return "%02d'%02d''" % (sec // 60, sec % 60)


def fmt_hms(sec):
    sec = int(round(sec))
    return "%02d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def parse_time(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)


def fmt_time(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _load_track_script():
    global _SCRIPT_MODULE
    if _SCRIPT_MODULE is None:
        spec = importlib.util.spec_from_file_location("zdty_local_track", SCRIPT_PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _SCRIPT_MODULE = mod
    return _SCRIPT_MODULE


def _point_at(cum, pts, dist):
    j = max(1, bisect.bisect_left(cum, dist))
    if j >= len(pts):
        return pts[-1]
    fr = (dist - cum[j - 1]) / (cum[j] - cum[j - 1]) if cum[j] > cum[j - 1] else 0.0
    return (pts[j - 1][0] + (pts[j][0] - pts[j - 1][0]) * fr,
            pts[j - 1][1] + (pts[j][1] - pts[j - 1][1]) * fr)


def _derive_seed(sport_id: str, begin_time: str, explicit_seed=None) -> int:
    if explicit_seed is not None:
        return int(explicit_seed)
    h = hashlib.sha256((str(sport_id) + "|" + begin_time).encode()).hexdigest()
    return int(h[:8], 16)


def generate_record(sport_id: str, begin_time: str | datetime, *, seed=None,
                    target_km: float | None = None, pace_sec: float | None = None,
                    athlete_name: str = "", xh: str | None = None,
                    phone_version: str | None = None) -> dict:
    """Generate a complete jsonsports dict.

    Deterministic for a given (sport_id, begin_time, seed). Distance falls in
    3.00–3.08 km by default. A supplied target_km is clamped to that range.
    """
    if isinstance(begin_time, datetime):
        begin_dt = begin_time.replace(tzinfo=TZ) if begin_time.tzinfo is None else begin_time.astimezone(TZ)
    else:
        begin_dt = parse_time(str(begin_time))
    begin_str = fmt_time(begin_dt)
    sd = _derive_seed(str(sport_id), begin_str, seed)
    rng = random.Random(sd)

    # ---- core targets ----
    if target_km is None:
        target_km = round(rng.uniform(DIST_MIN_KM, DIST_MAX_KM), 2)
        # Start at 3.00 km or above
        target_km = max(DIST_MIN_KM, min(DIST_MAX_KM, target_km))
    target_km = max(DIST_MIN_KM, min(DIST_MAX_KM, float(target_km)))
    target_m = target_km * 1000.0
    # Keep three full kilometer splits for a 3.00 km target
    sample_target_m = max(target_m, 3003.0)
    xh_val = xh if xh is not None else XH
    phone_val = phone_version if phone_version is not None else PHONE_VERSION
    if not xh_val or not phone_val:
        raise ValueError("Provide xh and phone_version in config.json or CLI options")
    if pace_sec is None:
        pace_sec = rng.uniform(PACE_MIN_SEC, PACE_MAX_SEC)
    # duration: pace around 400-470 s/km → 1200-1457 s
    duration = int(round(target_km * pace_sec))
    # Keep runs within 2-45 minutes
    duration = max(120, min(2700, duration))
    begin_ms = int(begin_dt.timestamp() * 1000)
    # ---- Base east-track route (WGS84), converted to GCJ02 ----
    G = _load_track_script()
    G.BASE_SEED = sd % 1_000_000
    raw = G.build_track()  # (lat, lon) WGS84 points, about 10 laps
    gcj = [wgs84_to_gcj02(la, lo) for la, lo in raw]

    # ---- per-record variation: scale/lane shift, start point, direction ----
    c_lat, c_lon = GCJ_CENTER
    scale = rng.uniform(0.97, 1.03)                    # Lane width variation
    sh_lat = rng.uniform(-2.2, 2.2) / 111132.0           # Overall offset in meters
    sh_lon = rng.uniform(-2.2, 2.2) / (111320.0 * math.cos(math.radians(c_lat)))
    scaled = [(c_lat + (la - c_lat) * scale + sh_lat,
               c_lon + (lo - c_lon) * scale + sh_lon) for la, lo in gcj]
    # Ten laps at 40 points per lap; start within the first lap
    start_i = rng.randrange(0, 40)
    route = scaled[start_i:] + scaled[:start_i]
    if rng.random() < 0.5:
        route = route[::-1]                              # Reverse direction for some records
    # cumulative length along route
    cum = [0.0]
    for i in range(1, len(route)):
        cum.append(cum[-1] + haversine_m(route[i - 1][0], route[i - 1][1],
                                         route[i][0], route[i][1]))
    # ---- sample count and speed profile ----
    N = max(3, int(round(duration / 2.0)) + 1)
    # About 2 s intervals with ±35 ms jitter and 0-2 GPS gaps of 6-11 s
    dts = [2000 + rng.randint(-35, 35) for _ in range(N - 1)]
    n_gaps = rng.choices([0, 1, 2], weights=[0.35, 0.45, 0.20])[0]
    for _ in range(n_gaps):
        idx_gap = rng.randrange(0, N - 1)
        dts[idx_gap] += rng.randint(6000, 11000)
    k_scale = (duration * 1000.0) / sum(dts)
    dts = [max(1, int(round(x * k_scale))) for x in dts]
    dts[-1] += duration * 1000 - sum(dts)
    ts = [begin_ms]
    for d in dts:
        ts.append(ts[-1] + d)
    # Variable speed multiplier, normalized by the actual time delta
    phase = rng.uniform(0, 2 * math.pi)
    mult = []
    for i in range(N):
        t = i / (N - 1)
        v = 1.0 + 0.07 * math.sin(2 * math.pi * 3.2 * t + phase) + rng.uniform(-0.025, 0.025)
        mult.append(max(0.6, v))
    s = [0.0]
    for i in range(1, N):
        s.append(s[-1] + mult[i] * dts[i - 1])
    total_s = s[-1]
    dist_frac = [x / total_s for x in s]
    # Fixed Gaussian jitter per point for stable iterations
    j_lat = [rng.gauss(0, MEAN_POINT_JITTER_M) / 111132.0 for _ in range(N)]
    j_lon = [rng.gauss(0, MEAN_POINT_JITTER_M) / (111320.0 * math.cos(math.radians(c_lat))) for _ in range(N)]
    j_lat[0] = j_lon[0] = 0.0

    # Trim iteratively until the chord-sum matches the target distance
    trim = sample_target_m
    last = None
    for _ in range(7):
        pts = []
        da = 0.0
        for i in range(N):
            d = trim * dist_frac[i]
            la, lo = _point_at(cum, route, min(d, cum[-1]))
            la += j_lat[i]
            lo += j_lon[i]
            if i > 0:
                da += haversine_m(pts[-1][0], pts[-1][1], la, lo)
            pts.append((la, lo))
        last = (pts, da)
        if da <= 0:
            break
        err = sample_target_m - da
        if abs(err) < 0.25:
            break
        trim *= sample_target_m / da
    pts, da = last
    # Nudge upward when the rounded odometer lands below 3.00
    if da < 3002.5:
        trim *= 3003.5 / da
        pts = []
        da = 0.0
        for i in range(N):
            d = trim * dist_frac[i]
            la, lo = _point_at(cum, route, min(d, cum[-1]))
            la += j_lat[i]
            lo += j_lon[i]
            if i > 0:
                da += haversine_m(pts[-1][0], pts[-1][1], la, lo)
            pts.append((la, lo))
    # ---- Timestamps ----
    end_ms = ts[-1]
    # ---- Coordinate array ----
    coordinate = []
    da_acc = 0.0
    # Accelerometer pattern from 2025 runs: first 30 normal, a few low, then 14.245955
    ac_special = {1: f"{rng.uniform(2.5, 5.0):.6f}", 2: f"{rng.uniform(2.8, 6.0):.6f}",
                  3: f"{rng.uniform(3.0, 7.5):.6f}"}
    # Add 1-3 late-run outliers; real tracks hold 4-10 unique values
    for _ in range(rng.randint(1, 3)):
        idx_ac = rng.randrange(20, max(21, N - 5))
        ac_special[idx_ac] = f"{rng.uniform(2.5, 15.0):.6f}"
    for i, (la, lo) in enumerate(pts):
        if i == 0:
            d = 0.0
            sp = 0.0
            ac = "30.000000"
            coordinate.append({"a": f"{la:.6f}", "o": f"{lo:.6f}", "t": str(ts[i]),
                               "ac": ac, "s": "0.000000", "d": "0.000000",
                               "da": "0.000000", "v": "1"})
            continue
        d = haversine_m(pts[i - 1][0], pts[i - 1][1], la, lo)
        da_acc += d
        dt_s = (ts[i] - ts[i - 1]) / 1000.0
        sp = d / dt_s * 3.6 if dt_s > 0 else 0.0
        if i in ac_special:
            ac = ac_special[i]
        else:
            ac = "14.245955"
        coordinate.append({"a": f"{la:.6f}", "o": f"{lo:.6f}", "t": str(ts[i]),
                           "ac": ac, "s": f"{sp:.6f}", "d": f"{d:.6f}",
                           "da": f"{da_acc:.6f}", "v": "1", "st": "0", "sta": "0"})
    total_m = da_acc
    odometer = total_m / 1000.0
    # ---- Per-kilometer split pace (seconds per km) ----
    pace_list = []
    nk = 1
    prev_cross_t = 0.0
    for i in range(1, N):
        prev_da = float(coordinate[i - 1]["da"])
        cur_da = float(coordinate[i]["da"])
        while nk * 1000.0 <= cur_da:
            if cur_da > prev_da:
                frac = (nk * 1000.0 - prev_da) / (cur_da - prev_da)
                t_cross = ts[i - 1] + frac * (ts[i] - ts[i - 1])
            else:
                t_cross = ts[i]
            t_cross_sec = (t_cross - begin_ms) / 1000.0
            seg = t_cross_sec - prev_cross_t
            prev_cross_t = t_cross_sec
            pace_list.append({"km": str(nk), "t": fmt_pace(seg)})
            nk += 1
    # ---- Minute speeds (km/h) ----
    minute = []
    for mn in range(1, int(duration // 60) + 2):
        lo_s = (mn - 1) * 60
        hi_s = min(mn * 60, duration)
        # Linear interpolation of cumulative distance at each second
        def da_at(sec):
            target_t = begin_ms + sec * 1000.0
            for j in range(1, N):
                if ts[j] >= target_t:
                    f = (target_t - ts[j - 1]) / (ts[j] - ts[j - 1]) if ts[j] > ts[j - 1] else 0
                    return float(coordinate[j - 1]["da"]) + f * (float(coordinate[j]["da"]) - float(coordinate[j - 1]["da"]))
            return float(coordinate[-1]["da"])
        kmh = (da_at(hi_s) - da_at(lo_s)) / 1000.0 * 3600.0 / max(1.0, hi_s - lo_s)
        minute.append({"min": str(mn), "v": f"{kmh:.6f}"})
    # ---- Derived fields ----
    avg_speed = odometer / (duration / 3600.0)
    avg_pace_sec = duration / odometer if odometer > 0 else 0
    step_rate = max(STEP_RATE_MIN, min(STEP_RATE_MAX, rng.gauss(STEP_RATE_MEAN, STEP_RATE_SD)))
    step_jitter = rng.uniform(-STEP_COUNT_JITTER, STEP_COUNT_JITTER)
    step_count = int(round(step_rate * duration / 60.0 + step_jitter))
    step_minute = step_count / (duration / 60.0)
    max_speed = max(float(p["s"]) for p in coordinate)
    calorie = odometer * rng.uniform(64.0, 70.0)
    end_dt = begin_dt + timedelta(seconds=duration)
    current_dt = end_dt + timedelta(seconds=rng.randint(2, 6))
    record = {
        "xh": xh_val, "sportId": str(sport_id), "currentDate": fmt_time(current_dt),
        "calorie": f"{calorie:.1f}", "odometer": f"{odometer:.2f}",
        "avgSpeed": f"{avg_speed:.1f}", "activeTime": fmt_hms(duration),
        "beganPoint": f"{pts[0][0]:.6f}|{pts[0][1]:.6f}",
        "endPoint": f"{pts[-1][0]:.6f}|{pts[-1][1]:.6f}",
        "isValid": "1", "planRouteName": "紫金港田径场", "modementMode": 2,
        "routePolylineBh": "", "endTime": fmt_time(end_dt),
        "beginTime": fmt_time(begin_dt), "routeId": "18",
        "phoneVersion": phone_val, "alreadyPassPoint": "", "name": athlete_name,
        "stepCount": step_count, "isValidReason": "", "pace": pace_list,
        "avgPace": fmt_pace(avg_pace_sec), "lastOdometerTime": rng.choice(["00:00:00", "00:00:01"]),
        "minuteSpeed": minute, "maxSpeedPerHour": round(max_speed, 2),
        "minSpeedPerHour": 0.0, "stepMinute": f"{step_minute:.2f}",
        "alreadyPassPointResult": "", "needPassPointCount": 0,
        "randomPointStr": [], "virtualGps": len(coordinate),
        "coordinate": coordinate, "sportImages": "",
    }
    return record


def _sign_and_submit(js: dict, config: dict):
    """Submit jsonsports through the local sign module."""
    import sign as S
    S.configure(config["secret"], config["token"], imei=config.get("imei", ""))
    return S.submit_savesports(js)


def main(argv=None):
    ap = argparse.ArgumentParser(description="ZJU sports record generator (GCJ02 east stadium track)")
    ap.add_argument("--sport-id", default=None, help="sportId to overwrite; a random UUID is used when omitted")
    ap.add_argument("--begin", default=None, help='Start time "YYYY-MM-DD HH:MM:SS"; default is the current time')
    ap.add_argument("--seed", type=int, default=None, help="Explicit seed; default derived from sportId+begin (stable and unique)")
    ap.add_argument("--target-km", type=float, default=None, help="Target distance in km (3.00-3.08 by default)")
    ap.add_argument("--pace", type=float, default=None, help="Target pace in seconds/km (random 432-460 by default)")
    ap.add_argument("--name", default=None, help="Athlete name; default from config.json athlete_name")
    ap.add_argument("--config", default=str(ROOT / "config.json"),
                    help="JSON config with token/secret/xh/phone_version/athlete_name")
    ap.add_argument("--out", default=None, help="Output path for the jsonsports JSON")
    ap.add_argument("--submit", action="store_true", help="POST and overwrite the server record")
    args = ap.parse_args(argv)

    cfg = {}
    cfg_path = Path(args.config)
    if cfg_path.exists():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    elif args.submit:
        ap.error("--submit requires --config with token and secret")

    sid = args.sport_id or str(uuid.uuid4())
    if args.begin:
        begin = parse_time(args.begin)
    else:
        # Preview start: now minus a typical run duration
        begin = datetime.now(TZ) - timedelta(minutes=23)
    js = generate_record(sid, begin, seed=args.seed, target_km=args.target_km,
                         pace_sec=args.pace, athlete_name=args.name or cfg.get("athlete_name", ""),
                         xh=cfg.get("xh"), phone_version=cfg.get("phone_version"))
    if args.out:
        Path(args.out).write_text(json.dumps(js, ensure_ascii=False, indent=1), encoding="utf-8")
        print("wrote", args.out)
    c = js["coordinate"]
    print("sportId=%s begin=%s odometer=%s activeTime=%s points=%d stepCount=%s stepMinute=%s avgPace=%s maxSpeed=%s paceSplits=%s" % (
        js["sportId"], js["beginTime"], js["odometer"], js["activeTime"], len(c),
        js["stepCount"], js["stepMinute"], js["avgPace"], js["maxSpeedPerHour"],
        [x["t"] for x in js["pace"]]))
    if args.submit:
        code, body = _sign_and_submit(js, cfg)
        print("submit:", code, body[:500].decode("utf-8", "replace"))
        try:
            parsed = json.loads(body)
            ok = code == "[200]" and parsed.get("code") == 200
        except Exception:
            ok = False
        if not ok:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
