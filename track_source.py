from __future__ import annotations

from datetime import datetime
from math import cos, pi, radians, sin, sqrt
from pathlib import Path
from random import Random
from xml.sax.saxutils import escape

# 这四个点直接沿用原脚本的轨道边界坐标。
# 下面所有轨迹都围绕这四个点来生成，不再引入新的地图或里程计算逻辑。
WEST_TOP = (30.307894, 120.077986)
WEST_BOTTOM = (30.307257, 120.078065)
EAST_TOP = (30.308093, 120.078836)
EAST_BOTTOM = (30.307228, 120.079004)

# 输出文件仍然放在 Downloads 目录，并带时间戳，避免覆盖历史结果。
OUTPUT = Path.home() / "Downloads" / f"running_track_10laps_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.gpx"

# 统一的随机种子入口。
# 每次运行先生成一个新的基础种子，保证每次导出的轨迹都不一样；
# 但在单次运行中，相同的种子派生路径仍然是可复现的。
BASE_SEED = Random().randint(0, 1_000_000)

# 这里保留原脚本的平面投影方式。
# 目的不是计算里程，而是把经纬度转成米制坐标，方便做平滑的随机扰动。
M_PER_DEG_LAT = 111132.0
AVG_LAT = sum(p[0] for p in (WEST_TOP, WEST_BOTTOM, EAST_TOP, EAST_BOTTOM)) / 4
M_PER_DEG_LON = 111320.0 * cos(radians(AVG_LAT))


def to_xy(lat: float, lon: float) -> tuple[float, float]:
    # 以左上角为原点，把经纬度转换到局部平面坐标。
    return ((lon - WEST_TOP[1]) * M_PER_DEG_LON, (lat - WEST_TOP[0]) * M_PER_DEG_LAT)


def to_ll(x: float, y: float) -> tuple[float, float]:
    # 将局部平面坐标再转回经纬度，供 GPX 输出使用。
    return (WEST_TOP[0] + y / M_PER_DEG_LAT, WEST_TOP[1] + x / M_PER_DEG_LON)


def sub(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    return (a[0] - b[0], a[1] - b[1])


def add(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    return (a[0] + b[0], a[1] + b[1])


def mul(a: tuple[float, float], scale: float) -> tuple[float, float]:
    return (a[0] * scale, a[1] * scale)


def dot(a: tuple[float, float], b: tuple[float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1]


def norm(a: tuple[float, float]) -> float:
    return sqrt(dot(a, a))


def unit(a: tuple[float, float]) -> tuple[float, float]:
    # 用于把方向向量标准化，后面生成直线和圆弧时都要靠它。
    length = norm(a)
    return (a[0] / length, a[1] / length)


def perp(a: tuple[float, float]) -> tuple[float, float]:
    # 二维向量的垂直方向。
    return (-a[1], a[0])


def lerp(a: tuple[float, float], b: tuple[float, float], t: float) -> tuple[float, float]:
    # 在 a 和 b 之间做线性插值，t=0 时是 a，t=1 时是 b。
    return add(a, mul(sub(b, a), t))


def point_rng(seed: int) -> Random:
    # 每个点都用独立随机源，避免整段轨迹共享同一个随机状态。
    return Random(seed)


def sample_straight(
    start: tuple[float, float],
    end: tuple[float, float],
    count: int,
    lateral_jitter_m: float,
    longitudinal_jitter_m: float,
    seed_offset: int,
) -> list[tuple[float, float]]:
    # 采样直线段：先按等分点排布，再沿着前进方向和侧向分别添加扰动。
    pts: list[tuple[float, float]] = []
    tangent = unit(sub(end, start))
    normal = unit(perp(tangent))

    for i in range(count):
        # 每个点的随机扰动都单独计算，保证噪声看起来更自然。
        rng = point_rng(BASE_SEED + seed_offset + i)
        t = i / max(1, count - 1)
        base = lerp(start, end, t)
        jt = rng.uniform(-longitudinal_jitter_m, longitudinal_jitter_m)
        jn = rng.uniform(-lateral_jitter_m, lateral_jitter_m)
        pts.append(add(add(base, mul(tangent, jt)), mul(normal, jn)))

    return pts


def sample_arc(
    start: tuple[float, float],
    end: tuple[float, float],
    bulge_direction: tuple[float, float],
    count: int,
    radial_jitter_m: float,
    seed_offset: int,
) -> list[tuple[float, float]]:
    # 采样弧线段：先摆成半圆，再给每个点一个独立的半径扰动。
    pts: list[tuple[float, float]] = []
    chord = sub(end, start)
    chord_len = norm(chord)
    if chord_len == 0:
        raise ValueError("Chord endpoints must differ")

    radius = chord_len / 2
    midpoint = mul(add(start, end), 0.5)
    along = unit(chord)
    normal = unit(perp(along))
    if dot(normal, bulge_direction) < 0:
        normal = mul(normal, -1.0)

    for i in range(count):
        # 这里的弧线抖动也保持独立随机，避免每一圈过于规则。
        rng = point_rng(BASE_SEED + seed_offset + i)
        t = i / max(1, count - 1)
        r = radius + rng.uniform(-radial_jitter_m, radial_jitter_m)
        theta = pi * t
        pts.append(
            (
                midpoint[0] + r * (-along[0] * cos(theta) + normal[0] * sin(theta)),
                midpoint[1] + r * (-along[1] * cos(theta) + normal[1] * sin(theta)),
            )
        )

    return pts


def build_lap(lap_seed: int) -> list[tuple[float, float]]:
    # 一圈由两段直线和两段半圆组成，顺序和原脚本保持一致。
    # 这里不再额外做“尾巴补点”或“里程控制”之类的逻辑，只保留最核心的轨迹生成。
    west_top_xy = to_xy(*WEST_TOP)
    west_bottom_xy = to_xy(*WEST_BOTTOM)
    east_top_xy = to_xy(*EAST_TOP)
    east_bottom_xy = to_xy(*EAST_BOTTOM)

    lap_points: list[tuple[float, float]] = []
    lap_points.extend(
        sample_straight(
            west_bottom_xy,
            west_top_xy,
            8,
            lateral_jitter_m=2.5,
            longitudinal_jitter_m=2.0,
            seed_offset=lap_seed + 1000,
        )
    )
    lap_points.extend(
        sample_arc(
            west_top_xy,
            east_top_xy,
            (0.0, 1.0),
            12,
            radial_jitter_m=4.5,
            seed_offset=lap_seed + 2000,
        )
    )
    lap_points.extend(
        sample_straight(
            east_top_xy,
            east_bottom_xy,
            8,
            lateral_jitter_m=2.5,
            longitudinal_jitter_m=2.0,
            seed_offset=lap_seed + 3000,
        )
    )
    lap_points.extend(
        sample_arc(
            east_bottom_xy,
            west_bottom_xy,
            (0.0, -1.0),
            12,
            radial_jitter_m=4.5,
            seed_offset=lap_seed + 4000,
        )
    )

    # 统一翻转方向，保证每圈输出顺序一致。
    return lap_points[::-1]


def build_track() -> list[tuple[float, float]]:
    # 固定跑 10 圈，不再暴露圈数、补点比例、下采样等额外开关。
    total_laps = 10

    all_points: list[tuple[float, float]] = []
    for lap_index in range(total_laps):
        # 每一圈使用不同的派生种子，这样圈与圈之间不会完全重合。
        all_points.extend(build_lap(lap_index * 10000))

    # 对最终点位再做一次轻微扰动。
    # 这一层仍然沿用原脚本的随机量：x 方向更小，y 方向略大。
    adjusted: list[tuple[float, float]] = []
    for i, point in enumerate(all_points):
        rng = point_rng(BASE_SEED + 500000 + i)
        offset_x = rng.uniform(-0.8, 0.8)
        offset_y = rng.uniform(-2.0, 2.0)
        adjusted.append((point[0] + offset_x, point[1] + offset_y))

    # 这里不做额外降采样，直接输出完整点列。
    track: list[tuple[float, float]] = []
    for x, y in adjusted:
        lat, lon = to_ll(x, y)
        track.append((lat, lon))

    return track


def main() -> None:
    # 先生成轨迹，再组装成 GPX。
    track = build_track()
    trkseg = "\n".join(
        f'      <trkpt lat="{lat:.8f}" lon="{lon:.8f}" />'
        for lat, lon in track
    )

    gpx = f'''<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Copilot" xmlns="http://www.topografix.com/GPX/1/1">
  <metadata>
    <name>{escape(OUTPUT.stem)}</name>
  </metadata>
  <trk>
    <name>{escape(OUTPUT.stem)}</name>
    <trkseg>
{trkseg}
    </trkseg>
  </trk>
</gpx>
'''

    OUTPUT.write_text(gpx, encoding="utf-8")
    print(f"wrote {OUTPUT}")
    print(f"laps=10")
    print(f"points={len(track)}")


if __name__ == "__main__":
    main()
