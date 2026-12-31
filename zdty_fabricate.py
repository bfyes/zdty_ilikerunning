#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""浙大体艺（ChingoItemZDTY 6.0.3）伪造运动记录生成器。

用途：
  - 生成一份字段自洽、可被 /api/l/v7/savesports 接受的 jsonsports（覆盖已有 sportId）；
  - 路程随机 3.00~3.20 km；配速、时长、步数/步频、分段配速、分钟速度、轨迹全部一致；
  - 轨迹基于本地 generate_running_track_10laps.py 的东操场路线，做 WGS84→GCJ02 转换，
    并按 seed 随机化：随机起点、方向、横向抖动、缩放、目标路程与配速；
  - 相同 (sportId, beginTime, seed) → 完全相同的 jsonsports（可复现）；
    不同 seed / sportId → 不同轨迹（不重复）。

只生成 payload 不需要联网：
  python3 zdty_fabricate.py --sport-id UUID --begin "2026-11-12 15:09:26" --out record.json
真正覆盖提交（读取本目录 config.json 的 token/secret，并使用纯 Python 签名）：
  python3 zdty_fabricate.py --config config.json --sport-id UUID --begin "2026-11-12 15:09:26" --submit
注意：submit 会真实覆盖服务端该 sportId 的记录并把 checkStatus 重置为待审核。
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
SCRIPT_PATH = str(Path(__file__).resolve().parent / "track_source.py")
# 转换后东操场（高德 GCJ02）的中心近似值，仅用于缩放/平移的参考点
GCJ_CENTER = (30.30523, 120.08330)
DIST_MIN_KM = 3.00
DIST_MAX_KM = 3.20
PACE_MIN_SEC = 400.0   # 6'40''/km
PACE_MAX_SEC = 470.0   # 7'50''/km
MEAN_POINT_JITTER_M = 0.35  # 额外高斯抖动（真实轨迹自身已有 1~3m 抖动）
_SCRIPT_MODULE = None


# ---------- 坐标转换 ----------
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
    """标准 WGS84 -> GCJ02（与 App/高德底图一致的东操场坐标）。"""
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
    """Generate one complete jsonsports dict.

    Deterministic given (sport_id, begin_time, seed). Distance is randomized in
    [3.00, 3.20] km unless target_km explicitly given (will be clamped).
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
        # 保证至少 3.00
        target_km = max(DIST_MIN_KM, min(DIST_MAX_KM, target_km))
    target_km = max(DIST_MIN_KM, min(DIST_MAX_KM, float(target_km)))
    target_m = target_km * 1000.0
    # ensure 3 full km splits even when target is exactly 3.00 (rounds to 3.00 either way)
    sample_target_m = max(target_m, 3003.0)
    xh_val = xh if xh is not None else XH
    phone_val = phone_version if phone_version is not None else PHONE_VERSION
    if not xh_val or not phone_val:
        raise ValueError("xh/phone_version 不能为空：请在 config.json 或参数里提供")
    if pace_sec is None:
        pace_sec = rng.uniform(PACE_MIN_SEC, PACE_MAX_SEC)
    # duration: pace around 400-470 s/km → 1200-1457 s
    duration = int(round(target_km * pace_sec))
    # keep realistic 2-45 min
    duration = max(120, min(2700, duration))
    begin_ms = int(begin_dt.timestamp() * 1000)
    # ---- base route from local east-track script (WGS84), convert to GCJ02 ----
    G = _load_track_script()
    G.BASE_SEED = sd % 1_000_000
    raw = G.build_track()  # list of (lat, lon) WGS84, 400 pts ≈ 10 laps
    gcj = [wgs84_to_gcj02(la, lo) for la, lo in raw]

    # ---- per-record variation: scale/lane shift, start point, direction ----
    c_lat, c_lon = GCJ_CENTER
    scale = rng.uniform(0.97, 1.03)                    # 内外道/宽度变化
    sh_lat = rng.uniform(-2.2, 2.2) / 111132.0           # 整体 ±1.2m
    sh_lon = rng.uniform(-2.2, 2.2) / (111320.0 * math.cos(math.radians(c_lat)))
    scaled = [(c_lat + (la - c_lat) * scale + sh_lat,
               c_lon + (lo - c_lon) * scale + sh_lon) for la, lo in gcj]
    # 10 laps in script -> 40 points per lap. Start within first lap.
    start_i = rng.randrange(0, 40)
    route = scaled[start_i:] + scaled[:start_i]
    if rng.random() < 0.5:
        route = route[::-1]                              # 反向跑（部分记录）
    # cumulative length along route
    cum = [0.0]
    for i in range(1, len(route)):
        cum.append(cum[-1] + haversine_m(route[i - 1][0], route[i - 1][1],
                                         route[i][0], route[i][1]))
    # ---- sample count and speed profile ----
    N = max(3, int(round(duration / 2.0)) + 1)
    # timestamps: ~2s interval with ±35ms jitter + 0~2 GPS gaps (6~11s) like real runs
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
    # variable-speed multiplier; normalize to total distance fraction using actual dt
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
    # fixed jitter per point (meters, gaussian) so iterations are consistent
    j_lat = [rng.gauss(0, MEAN_POINT_JITTER_M) / 111132.0 for _ in range(N)]
    j_lon = [rng.gauss(0, MEAN_POINT_JITTER_M) / (111320.0 * math.cos(math.radians(c_lat))) for _ in range(N)]
    j_lat[0] = j_lon[0] = 0.0

    # iterate trim so that ACTUAL chord-sum of sampled points ≈ target_m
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
    # If convergence ended slightly low and 2-dec odometer falls below 3.00, nudge up once.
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
    # ---- timestamps (already built above) ----
    end_ms = ts[-1]
    # ---- build coordinate array ----
    coordinate = []
    da_acc = 0.0
    # ac pattern matching 2025 real runs: first 30, next few random low, rest 14.245955
    ac_special = {1: f"{rng.uniform(2.5, 5.0):.6f}", 2: f"{rng.uniform(2.8, 6.0):.6f}",
                  3: f"{rng.uniform(3.0, 7.5):.6f}"}
    # 1~3 random ac outliers later in the run (real tracks have 4~10 unique ac values)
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
    # ---- split pace (per-km split duration, not cumulative!) ----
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
    # ---- minute speeds (km/h) ----
    minute = []
    for mn in range(1, int(duration // 60) + 2):
        lo_s = (mn - 1) * 60
        hi_s = min(mn * 60, duration)
        # linear interpolation of cumulative distance at time sec
        def da_at(sec):
            target_t = begin_ms + sec * 1000.0
            for j in range(1, N):
                if ts[j] >= target_t:
                    f = (target_t - ts[j - 1]) / (ts[j] - ts[j - 1]) if ts[j] > ts[j - 1] else 0
                    return float(coordinate[j - 1]["da"]) + f * (float(coordinate[j]["da"]) - float(coordinate[j - 1]["da"]))
            return float(coordinate[-1]["da"])
        kmh = (da_at(hi_s) - da_at(lo_s)) / 1000.0 * 3600.0 / max(1.0, hi_s - lo_s)
        minute.append({"min": str(mn), "v": f"{kmh:.6f}"})
    # ---- derived fields ----
    avg_speed = odometer / (duration / 3600.0)
    avg_pace_sec = duration / odometer if odometer > 0 else 0
    step_rate = rng.uniform(105.0, 119.0)          # 60-120 allowed
    step_count = int(round(step_rate * duration / 60.0))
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
    """Submit jsonsports to /api/l/v7/savesports using bundled zdty_sign.py."""
    import zdty_sign as S
    S.configure(config["secret"], config["token"], imei=config.get("imei", ""))
    return S.submit_savesports(js)


def main(argv=None):
    ap = argparse.ArgumentParser(description="浙大体艺完美运动记录生成器（GCJ02 东操场轨迹）")
    ap.add_argument("--sport-id", default=None, help="要覆盖的 sportId；不给则随机生成一个")
    ap.add_argument("--begin", default=None, help='开始时间 "YYYY-MM-DD HH:MM:SS"；不给则用当前时间')
    ap.add_argument("--seed", type=int, default=None, help="显式种子；缺省由 sportId+begin 派生（稳定且每条不同）")
    ap.add_argument("--target-km", type=float, default=None, help="目标路程 km（限制在 3.00~3.20）")
    ap.add_argument("--pace", type=float, default=None, help="目标配速 秒/公里（默认随机 400~470）")
    ap.add_argument("--name", default=None, help="姓名；缺省读 config.json 的 athlete_name")
    ap.add_argument("--config", default=str(Path(__file__).resolve().parent / "config.json"),
                    help="包含 token/secret/xh/phone_version/athlete_name 的 JSON")
    ap.add_argument("--out", default=None, help="输出 jsonsports JSON 的路径")
    ap.add_argument("--submit", action="store_true", help="真正 POST 覆盖提交（注意修改服务端）")
    args = ap.parse_args(argv)

    cfg = {}
    cfg_path = Path(args.config)
    if cfg_path.exists():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    elif args.submit:
        ap.error("--submit 需要 --config 指向包含 token/secret 的 JSON")

    sid = args.sport_id or str(uuid.uuid4())
    if args.begin:
        begin = parse_time(args.begin)
    else:
        # default: now minus a realistic run duration (for preview only)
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
