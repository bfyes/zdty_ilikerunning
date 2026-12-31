from __future__ import annotations

from datetime import datetime
from math import cos, pi, radians, sin, sqrt
from pathlib import Path
from random import Random
from xml.sax.saxutils import escape

# Stadium boundary coordinates (WGS84).
# All generated points stay inside these boundaries.
WEST_TOP = (30.307894, 120.077986)
WEST_BOTTOM = (30.307257, 120.078065)
EAST_TOP = (30.308093, 120.078836)
EAST_BOTTOM = (30.307228, 120.079004)

# Default output: timestamped GPX in Downloads.
OUTPUT = Path.home() / "Downloads" / f"running_track_10laps_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.gpx"

# Seed handling.
# Derive a fresh base seed per run;
# per-run seed derivation stays reproducible.
BASE_SEED = Random().randint(0, 1_000_000)

# Local planar projection.
# Convert lat/lon to meters for local jitter.
M_PER_DEG_LAT = 111132.0
AVG_LAT = sum(p[0] for p in (WEST_TOP, WEST_BOTTOM, EAST_TOP, EAST_BOTTOM)) / 4
M_PER_DEG_LON = 111320.0 * cos(radians(AVG_LAT))


def to_xy(lat: float, lon: float) -> tuple[float, float]:
    # WGS84 to local meters, origin at top-left.
    return ((lon - WEST_TOP[1]) * M_PER_DEG_LON, (lat - WEST_TOP[0]) * M_PER_DEG_LAT)


def to_ll(x: float, y: float) -> tuple[float, float]:
    # Local meters back to WGS84 for GPX output.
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
    # Normalize direction vectors.
    length = norm(a)
    return (a[0] / length, a[1] / length)


def perp(a: tuple[float, float]) -> tuple[float, float]:
    # Perpendicular 2D vector.
    return (-a[1], a[0])


def lerp(a: tuple[float, float], b: tuple[float, float], t: float) -> tuple[float, float]:
    # Linear interpolation between a and b.
    return add(a, mul(sub(b, a), t))


def point_rng(seed: int) -> Random:
    # Independent RNG per point.
    return Random(seed)


def sample_straight(
    start: tuple[float, float],
    end: tuple[float, float],
    count: int,
    lateral_jitter_m: float,
    longitudinal_jitter_m: float,
    seed_offset: int,
) -> list[tuple[float, float]]:
    # Sample a straight segment with along/lateral jitter.
    pts: list[tuple[float, float]] = []
    tangent = unit(sub(end, start))
    normal = unit(perp(tangent))

    for i in range(count):
        # Independent jitter per point.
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
    # Sample a semicircle with independent radius jitter.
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
        # Independent arc jitter.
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
    # One lap: two straights and two semicircles.
    # Keep the core track generator.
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

    # Reverse direction for consistent lap order.
    return lap_points[::-1]


def build_track() -> list[tuple[float, float]]:
    # Fixed 10-lap run.
    total_laps = 10

    all_points: list[tuple[float, float]] = []
    for lap_index in range(total_laps):
        # Derive a seed per lap.
        all_points.extend(build_lap(lap_index * 10000))

    # Apply a final small jitter.
    # X jitter is smaller than Y jitter.
    adjusted: list[tuple[float, float]] = []
    for i, point in enumerate(all_points):
        rng = point_rng(BASE_SEED + 500000 + i)
        offset_x = rng.uniform(-0.8, 0.8)
        offset_y = rng.uniform(-2.0, 2.0)
        adjusted.append((point[0] + offset_x, point[1] + offset_y))

    # Output the full point list.
    track: list[tuple[float, float]] = []
    for x, y in adjusted:
        lat, lon = to_ll(x, y)
        track.append((lat, lon))

    return track


def main() -> None:
    # Build the track, then assemble GPX.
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
