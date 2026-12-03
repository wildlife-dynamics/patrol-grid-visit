"""Build the synthetic mock-IO fixtures for the test cases that run with `mock_io: true`.

    pixi run --manifest-path ecoscope-workflows-patrol-grid-visit-workflow/pixi.toml -e default \
        python dev/fixtures/build_mock_fixtures.py

Writes, into dev/mock-io/, what the three EarthRanger tasks would load, with the columns and types of
ecoscope's own fixtures:

- get-patrols.example-return.parquet: the patrols (get_patrols).
- get-patrol-observations-from-patrols-df.example-return.parquet: their track points, each with its
  leg's patrol_segment_id (get_patrol_observations_from_patrols_df).
- get-patrol-segments-from-patrols-df.example-return.parquet: their legs, with each leg's active
  time (get_patrol_segments_from_patrols_df).

Made-up patrols from one ranger post in a made-up area (about 20 x 16 km) over June 2025:

- 28 foot patrols ("Foot Patrol", foot_patrol): dropped off somewhere along one of the tracks, out
  along it to one of the ten usual beats, a loop round the beat, and back the same way. A fix every
  10 minutes at about 3 km/h. About a third stop for an hour halfway: two legs with a pause between,
  which Clip Tracks to Patrol Legs takes out.
- 12 vehicle patrols ("Vehicle Patrol", vehicle_patrol): along two or three tracks at about 20 km/h,
  a fix every 5 minutes.

Beats are walked again and again and the tracks to them even more, while the ground between is
rarely visited: a clear gradient on the map. Everything is generated (seeded, so a re-run writes the
same files): no EarthRanger data. dev/pytest-cli.sh points the three tasks at these files for every
mock_io case. Re-run this script rather than editing the files.
"""

from __future__ import annotations

import math
import random
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point

OUT = Path(__file__).resolve().parent.parent / "mock-io"
PAUSE = timedelta(hours=1)
SEED = 20261203
# A made-up area in the Kenyan Rift highlands: a place only, no data from there.
CENTRE = (35.70, -0.55)  # longitude, latitude of the ranger post
EAT = timezone(timedelta(hours=3))
MONTH_START = datetime(2025, 6, 1, tzinfo=EAT)

# Tracks from the post, as waypoints in km east / north of it.
TRACKS = {
    "east": [(0, 0), (3, 0.4), (6, 0.2), (9, 1.0), (12, 0.6)],
    "north": [(0, 0), (0.6, 2.5), (1.8, 5.0), (1.2, 7.5)],
    "south-east": [(0, 0), (2.0, -2.0), (4.5, -3.2), (7.0, -5.5)],
    "west": [(0, 0), (-2.5, -0.5), (-5.0, 0.6), (-7.0, 0.2)],
    "river": [(3, 0.4), (4.0, 2.8), (6.5, 4.2), (9.0, 4.0)],
}
# The usual foot beats: (track, how far along it, loop radius in km, direction of the loop in degrees).
BEATS = [
    ("east", 0.45, 1.2, 100), ("east", 0.85, 1.4, 290), ("north", 0.55, 1.0, 180),
    ("north", 0.95, 1.3, 40), ("south-east", 0.5, 1.1, 230), ("south-east", 0.9, 1.4, 320),
    ("west", 0.6, 1.2, 120), ("west", 0.95, 1.0, 250), ("river", 0.5, 0.9, 140), ("river", 0.95, 1.1, 20),
]
PATROL_TYPES = {
    "foot_patrol": ("Foot Patrol", "3f0c3a52-6b1e-4f4a-9a57-6f5b1d0e2a11"),
    "vehicle_patrol": ("Vehicle Patrol", "8d2e7c14-0a9b-4c3d-b6e1-2f7a9c5d4b22"),
}


WEIGHTS = np.array([5, 3, 4, 2, 3, 2, 3, 1, 2, 1], dtype=float) / 26


def _uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _to_lonlat(x_km: float, y_km: float) -> tuple[float, float]:
    lat = CENTRE[1] + y_km / 110.574
    lon = CENTRE[0] + x_km / (111.320 * math.cos(math.radians(CENTRE[1])))
    return lon, lat


def _part(track: list[tuple[float, float]], fraction: float) -> list[tuple[float, float]]:
    """The track from its start to `fraction` of its length."""
    lengths = [math.dist(a, b) for a, b in zip(track, track[1:])]
    left = fraction * sum(lengths)
    out = [track[0]]
    for (a, b), seg in zip(zip(track, track[1:]), lengths):
        if left >= seg:
            out.append(b)
            left -= seg
            continue
        t = left / seg
        out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
        break
    return out


def _loop(centre: tuple[float, float], radius: float, heading: float, rng: random.Random) -> list[tuple[float, float]]:
    """A loop off the track towards `heading` (degrees), starting and ending at `centre`; a little
    different each time it is walked."""
    start = math.radians(heading + rng.uniform(-15, 15))
    n = 10
    pts = [centre]
    ox, oy = centre[0] + radius * math.cos(start), centre[1] + radius * math.sin(start)
    for k in range(n + 1):
        a = start + math.pi + 2 * math.pi * k / n
        r = radius * rng.uniform(0.85, 1.1)
        pts.append((ox + r * math.cos(a), oy + r * math.sin(a)))
    pts.append(centre)
    return pts


def _walk(route: list[tuple[float, float]], speed_kmh: float, step_min: float, rng: random.Random):
    """Fixes along `route` every `step_min` minutes at about `speed_kmh`, with GPS-like scatter."""
    step_km = speed_kmh * step_min / 60
    fixes = [route[0]]
    walked = 0.0  # km along the route at the start of the current leg
    target = step_km * rng.uniform(0.8, 1.2)  # km along the route of the next fix
    for a, b in zip(route, route[1:]):
        seg = math.dist(a, b)
        while seg > 0 and target <= walked + seg:
            t = (target - walked) / seg
            fixes.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            target += step_km * rng.uniform(0.8, 1.2)
        walked += seg
    fixes.append(route[-1])
    return [(x + rng.gauss(0, 0.05), y + rng.gauss(0, 0.05)) for x, y in fixes]


def build(rng: random.Random) -> tuple[pd.DataFrame, gpd.GeoDataFrame, pd.DataFrame]:
    """The patrols, their track points and their legs."""
    template = gpd.read_parquet(_ecoscope_fixture("get-patrol-observations"))
    leg_template = pd.read_parquet(_ecoscope_fixture("get-patrol-segments-from-patrols-df"))
    patrols: list[dict] = []
    legs: list[dict] = []
    np_rng = np.random.default_rng(SEED)
    names = list(TRACKS)
    rows: list[dict] = []
    serial = 1001
    rangers = [(f"ranger_{i}", _uuid(rng), _uuid(rng)) for i in range(1, 7)]
    plans = [("foot_patrol", i) for i in range(28)] + [("vehicle_patrol", i) for i in range(12)]
    for kind, _ in plans:
        if kind == "foot_patrol":
            # the nearer beats more often
            name, along, radius, heading = BEATS[int(np_rng.choice(len(BEATS), p=WEIGHTS))]
            out = _part(TRACKS[name], along)
            out = out[min(len(out) - 1, rng.randrange(len(out))):] if rng.random() < 0.5 else out  # dropped off
            route = out + _loop(out[-1], radius, heading, rng)[1:] + out[::-1][1:]
            speed, step = rng.uniform(2.6, 3.6), 10
        else:
            picks = rng.sample(names[:4], k=rng.choice([2, 3]))
            route = []
            for name in picks:
                there = _part(TRACKS[name], rng.uniform(0.7, 1.0))
                route += there + there[::-1][1:]
            speed, step = rng.uniform(16, 24), 5
        fixes = _walk(route, speed, step, rng)
        day = rng.randrange(30)
        start = MONTH_START + timedelta(days=day, hours=rng.uniform(6, 9))
        # a pause halfway (foot patrols, about a third): the fixes after it come an hour later
        pause_at = len(fixes) // 2 if kind == "foot_patrol" and rng.random() < 0.35 else None
        times = [start + timedelta(minutes=step * k) + (PAUSE if pause_at is not None and k >= pause_at else timedelta())
                 for k in range(len(fixes))]
        end = times[-1]
        subject, subject_id, source = rangers[rng.randrange(len(rangers))]
        patrol_id = _uuid(rng)
        label, type_id = PATROL_TYPES[kind]
        bounds = [0, pause_at, len(fixes)] if pause_at is not None else [0, len(fixes)]
        leg_of = {}
        for a, b in zip(bounds, bounds[1:]):
            leg_id = _uuid(rng)
            leg_of.update({k: leg_id for k in range(a, b)})
            leg_start, leg_end = times[a], times[b - 1]
            legs.append({
                "patrol_id": patrol_id,
                "patrol_serial_number": str(serial),
                "patrol_segment_id": leg_id,
                "patrol_type": kind,
                "patrol_subject": subject,
                "segment_start": leg_start.astimezone(timezone.utc),
                "segment_end": leg_end.astimezone(timezone.utc),
                "leg_active_seconds": (leg_end - leg_start).total_seconds(),
                "leg_member_days": 1.0,
                "patrol_team": None,
                "patrol_members": [],
                "patrol_assets": [],
                "patrol_segment_details": "{}",
                "patrol_type_details": "{}",
                "patrol_elapsed_seconds": (end - start).total_seconds(),
            })
        patrols.append({
            "id": patrol_id,
            "priority": 0,
            "state": "done",
            "objective": f"Synthetic {label.lower()}",
            "serial_number": serial,
            "title": f"Synthetic {label}",
            "files": [],
            "notes": [],
            "patrol_segments": [{"id": leg_of[a], "patrol_type": kind} for a in bounds[:-1]],
            "updates": [],
        })
        for k, (x, y) in enumerate(fixes):
            lon, lat = _to_lonlat(x, y)
            t = times[k].astimezone(timezone.utc)
            point_id = _uuid(rng)
            rows.append({
                "id": point_id,
                "extra__id": point_id,
                "extra__location": {"latitude": lat, "longitude": lon},
                "extra__created_at": t + timedelta(seconds=rng.uniform(5, 90)),
                "extra__recorded_at": t,
                "extra__source": source,
                "extra__exclusion_flags": 0,
                "extra__subject_id": subject_id,
                "geometry": Point(lon, lat),
                "groupby_col": patrol_id,
                "fixtime": t,
                "junk_status": False,
                "patrol_id": patrol_id,
                "patrol_title": f"Synthetic {label}",
                "patrol_serial_number": serial,
                "patrol_start_time": start.isoformat(),
                "patrol_end_time": end.isoformat(),
                "patrol_type": type_id,
                "patrol_type__value": kind,
                "patrol_type__display": label,
                "patrol_status": "done",
                "patrol_subject": subject,
                "patrol_segment_id": leg_of[k],
            })
        serial += 1
    gdf = gpd.GeoDataFrame(pd.DataFrame(rows).set_index("id"), geometry="geometry", crs="EPSG:4326")
    for col in ("extra__created_at", "extra__recorded_at", "fixtime"):
        gdf[col] = pd.to_datetime(gdf[col], utc=True).astype(template[col].dtype)
    for col in ("extra__exclusion_flags", "patrol_serial_number"):
        gdf[col] = gdf[col].astype(template[col].dtype)
    gdf = gdf.sort_values(["patrol_serial_number", "fixtime"])
    leg_df = pd.DataFrame(legs)[list(leg_template.columns)]
    return pd.DataFrame(patrols), gdf[[*template.columns, "patrol_segment_id"]], leg_df


def _ecoscope_fixture(task: str) -> Path:
    """One of ecoscope's own fixtures, whose columns the synthetic ones copy."""
    import ecoscope.platform.tasks.io as io_tasks

    return Path(io_tasks.__file__).parent / f"{task}.example-return.parquet"


def main() -> None:
    patrols, obs, legs = build(random.Random(SEED))
    OUT.mkdir(parents=True, exist_ok=True)
    patrols.to_parquet(OUT / "get-patrols.example-return.parquet")
    obs.to_parquet(OUT / "get-patrol-observations-from-patrols-df.example-return.parquet")
    legs.to_parquet(OUT / "get-patrol-segments-from-patrols-df.example-return.parquet")
    print(f"{len(patrols)} patrols, {len(legs)} legs, {len(obs)} fixes, "
          f"{obs.fixtime.min():%Y-%m-%d} to {obs.fixtime.max():%Y-%m-%d}, "
          f"{obs.patrol_type__value.value_counts().to_dict()}")


if __name__ == "__main__":
    main()
