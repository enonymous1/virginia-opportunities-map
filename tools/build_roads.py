#!/usr/bin/env python3
"""Build orientation geometry (data/road_paths.json).

Source: U.S. Census Bureau TIGER/Line 2025 primary roads
(tl_2025_us_primaryroads, public domain). Only Interstate routes
(RTTYP ``I``, plain ``I-<number>`` names -- business/HOV variants
excluded) and U.S. routes (RTTYP ``U``) are kept; named-road
duplicates of the same corridors (RTTYP ``M``) and state routes
are not shipped (state-route numbers repeat across the bordering
states and the primary-roads file carries only a selected subset,
so a state layer would read as a complete network when it is not).

Geometry is projected with the same Virginia-tuned Albers into
the 960x510 viewBox as map_paths/ghost_paths, clipped to that
viewBox, Douglas-Peucker simplified in viewBox pixels, then
clipped at build time to the drawn geography -- the union of
the 133 locality polygons and the 45 ghost-ring polygons, parsed
from the shipped map_paths/ghost_paths so lines end exactly at
the visible edge (corridors still cross the ghost ring: I-95
through DC/Maryland, I-81 into Tennessee; nothing wanders over
the empty background beyond the ring). Build-time clipping was
chosen over a runtime SVG clipPath: it shrinks the lazy payload
(routes wholly outside the ring drop out entirely) and avoids
re-clipping against 178 polygons on every zoom repaint.
Emitted as relative-delta paths. Shield anchors are curated approximate
lon/lat points snapped to the nearest point on their route at
build time (a snap farther than 12 viewBox px fails loud, so a
route renumbering cannot silently misplace a shield). Locality
label anchors are largest-polygon centroids from
data/virginia-localities.geojson in the same projection.

The payload is lazy-loaded by the page (default on, fetched after
first paint) so it stays out of the initial-payload budget; its
own gzip cap lives in tools/check_site.py. Interstates are
orientation only -- no figure on the site is derived from them.

Usage:
    python3 tools/build_roads.py [--offline] [--cache-dir DIR]
"""

from __future__ import annotations

import argparse
import io
import json
import math
import re
import struct
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_boundaries import num, project, read_dbf  # noqa: E402
from crosswalks import (  # noqa: E402
    DATA,
    read_localities,
    resolve,
    sha256_of,
    update_fragment,
)

SOURCE_URL = "https://www2.census.gov/geo/tiger/TIGER2025/PRIMARYROADS/tl_2025_us_primaryroads.zip"
VIEW_W, VIEW_H, PAD = 960, 510, 12
# Simplification tolerance in viewBox pixels. 0.55px keeps curves
# honest at deep zoom (the viewBox is 960 wide; deep zoom shows
# ~120-300 of it) while the lazy payload stays small.
INTERSTATE_TOLERANCE = 0.55
US_ROUTE_TOLERANCE = 0.7

# Shield anchors: route -> [(approx lon, approx lat, tier)].
# Tier 1 = primary Virginia interstates, shown at state view;
# tier 2 = auxiliaries / neighboring-state primaries, mid zoom;
# tier 3 = short urban auxiliaries, deep zoom only. Anchors snap
# to the nearest point on the route geometry at build time.
SHIELDS: dict[str, list[tuple[float, float, int]]] = {
    "64": [(-79.85, 37.8, 1), (-76.95, 37.42, 1), (-78.55, 38.02, 2)],
    "66": [(-78.05, 38.88, 1)],
    "74": [(-80.62, 36.48, 2)],
    "77": [(-81.05, 36.95, 1), (-81.08, 37.22, 2)],
    "81": [(-81.85, 36.85, 1), (-78.3, 39.05, 1), (-80.45, 37.15, 2)],
    "85": [(-77.95, 36.72, 1), (-77.45, 37.15, 2)],
    "95": [(-77.45, 38.3, 1), (-77.35, 37.02, 1), (-77.62, 36.68, 2)],
    "195": [(-77.48, 37.56, 2)],
    "264": [(-76.22, 36.84, 2)],
    "295": [(-77.32, 37.62, 2), (-77.42, 37.25, 3)],
    "395": [(-77.1, 38.86, 2)],
    "464": [(-76.28, 36.8, 3)],
    "495": [(-77.18, 38.92, 2)],
    "564": [(-76.3, 36.92, 3)],
    "581": [(-79.97, 37.29, 2)],
    "664": [(-76.4, 36.95, 3)],
    # Neighboring-state primaries whose route enters the ghost
    # ring. Anchors outside the drawn geography (I-68/73/79/83/
    # 695) were removed with the union clip: their lines no
    # longer render there, so a shield would float on background.
    "26": [(-82.55, 36.55, 3)],
    "70": [(-77.72, 39.62, 2)],
    "270": [(-77.28, 39.12, 3)],
    "381": [(-82.2, 36.62, 3)],
}


def read_shp_polylines(data: bytes) -> list[list[list[tuple[float, float]]]]:
    if struct.unpack(">i", data[0:4])[0] != 9994:
        raise ValueError("not a shapefile (bad file code)")
    records, pos = [], 100
    while pos < len(data):
        _rec, content_words = struct.unpack(">2i", data[pos : pos + 8])
        content = data[pos + 8 : pos + 8 + content_words * 2]
        shape_type = struct.unpack("<i", content[0:4])[0]
        if shape_type == 0:
            records.append([])
        elif shape_type == 3:  # PolyLine
            num_parts, num_points = struct.unpack("<2i", content[36:44])
            starts = list(struct.unpack(f"<{num_parts}i", content[44 : 44 + 4 * num_parts]))
            base = 44 + 4 * num_parts
            points = [
                struct.unpack("<2d", content[base + 16 * i : base + 16 * (i + 1)])
                for i in range(num_points)
            ]
            parts = []
            for j, start in enumerate(starts):
                end = starts[j + 1] if j + 1 < num_parts else num_points
                parts.append(points[start:end])
            records.append(parts)
        else:
            raise ValueError(f"unsupported shape type {shape_type}")
        pos += 8 + content_words * 2
    return records


def projection() -> tuple[float, float, float]:
    """Scale/offset from the Virginia geojson, exactly as
    build_boundaries derives it, so roads align pixel-for-pixel
    with map_paths/ghost_paths."""
    geojson = json.loads((DATA / "virginia-localities.geojson").read_text("utf-8"))
    min_x = min_y = math.inf
    max_x = max_y = -math.inf
    for feature in geojson["features"]:
        geometry = feature["geometry"]
        polygons = (
            geometry["coordinates"]
            if geometry["type"] == "MultiPolygon"
            else [geometry["coordinates"]]
        )
        for polygon in polygons:
            for ring in polygon:
                for lon, lat in ring:
                    x, y = project(lon, lat)
                    min_x, max_x = min(min_x, x), max(max_x, x)
                    min_y, max_y = min(min_y, y), max(max_y, y)
    scale = min((VIEW_W - PAD * 2) / (max_x - min_x), (VIEW_H - PAD * 2) / (max_y - min_y))
    offset_x = (VIEW_W - (max_x - min_x) * scale) / 2 - min_x * scale
    offset_y = (VIEW_H - (max_y - min_y) * scale) / 2 - min_y * scale
    return scale, offset_x, offset_y


def simplify_line(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    """Douglas-Peucker for an open polyline (viewBox pixels)."""
    if len(points) <= 2 or tolerance <= 0:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        x1, y1 = points[first]
        x2, y2 = points[last]
        dx, dy = x2 - x1, y2 - y1
        length_sq = dx * dx + dy * dy
        worst_index, worst_distance = -1, tolerance
        for i in range(first + 1, last):
            x, y = points[i]
            if length_sq == 0:
                distance = math.hypot(x - x1, y - y1)
            else:
                distance = abs(dy * x - dx * y + x2 * y1 - y2 * x1) / math.sqrt(length_sq)
            if distance > worst_distance:
                worst_index, worst_distance = i, distance
        if worst_index >= 0:
            keep[worst_index] = True
            stack.append((first, worst_index))
            stack.append((worst_index, last))
    return [p for p, kept in zip(points, keep, strict=True) if kept]


def clip_segment(
    a: tuple[float, float], b: tuple[float, float]
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Liang-Barsky clip to the viewBox rectangle."""
    x1, y1 = a
    dx, dy = b[0] - x1, b[1] - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1), (dx, VIEW_W - x1), (-dy, y1), (dy, VIEW_H - y1)):
        if p == 0:
            if q < 0:
                return None
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return None
                t0 = max(t0, r)
            else:
                if r < t0:
                    return None
                t1 = min(t1, r)
    return ((x1 + dx * t0, y1 + dy * t0), (x1 + dx * t1, y1 + dy * t1))


def clip_line(line: list[tuple[float, float]]) -> list[list[tuple[float, float]]]:
    out: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for a, b in zip(line, line[1:], strict=False):
        clipped = clip_segment(a, b)
        if clipped is None:
            if len(current) > 1:
                out.append(current)
            current = []
            continue
        if (
            current
            and math.hypot(current[-1][0] - clipped[0][0], current[-1][1] - clipped[0][1]) < 1e-6
        ):
            current.append(clipped[1])
        else:
            if len(current) > 1:
                out.append(current)
            current = [clipped[0], clipped[1]]
    if len(current) > 1:
        out.append(current)
    return out


def parse_drawn_path(d: str) -> list[list[tuple[float, float]]]:
    """Parse a shipped map_paths/ghost_paths ``d`` (absolute M,
    relative l deltas, Z) back into polygon rings."""
    rings = []
    for chunk in d.split("M"):
        chunk = chunk.strip().rstrip("Z")
        if not chunk:
            continue
        head, _, deltas = chunk.partition("l")
        x_str, y_str = head.split(",")
        x, y = float(x_str), float(y_str)
        ring = [(x, y)]
        for pair in deltas.split():
            dx, dy = pair.split(",")
            x, y = x + float(dx), y + float(dy)
            ring.append((x, y))
        rings.append(ring)
    return rings


class DrawnUnion:
    """The drawn geography: 133 locality + 45 ghost polygons,
    parsed from the shipped path files so the road clip ends
    exactly at the visible edge. Point-in-union is per-feature
    even-odd (holes handled, shared borders never cancel)."""

    def __init__(self) -> None:
        self.features: list[
            tuple[list[list[tuple[float, float]]], tuple[float, float, float, float]]
        ] = []
        for filename, d_index in (("map_paths.json", 1), ("ghost_paths.json", 3)):
            payload = json.loads((DATA / filename).read_text("utf-8"))
            for row in payload["rows"]:
                rings = parse_drawn_path(row[d_index])
                xs = [p[0] for ring in rings for p in ring]
                ys = [p[1] for ring in rings for p in ring]
                self.features.append((rings, (min(xs), min(ys), max(xs), max(ys))))
        if len(self.features) != 178:
            raise SystemExit(f"drawn union: {len(self.features)} features != 133 + 45")
        # Edge grid (40px cells) so segment clipping only tests
        # polygon edges near the segment.
        self.cell = 40.0
        self.edge_grid: dict[
            tuple[int, int], list[tuple[tuple[float, float], tuple[float, float]]]
        ] = {}
        for rings, _bbox in self.features:
            for ring in rings:
                for a, b in zip(ring, ring[1:] + ring[:1], strict=False):
                    for cx in range(
                        int(min(a[0], b[0]) // self.cell), int(max(a[0], b[0]) // self.cell) + 1
                    ):
                        for cy in range(
                            int(min(a[1], b[1]) // self.cell), int(max(a[1], b[1]) // self.cell) + 1
                        ):
                            self.edge_grid.setdefault((cx, cy), []).append((a, b))

    def contains(self, point: tuple[float, float]) -> bool:
        x, y = point
        for rings, bbox in self.features:
            if not (bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3]):
                continue
            inside = False
            for ring in rings:
                for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=False):
                    if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                        inside = not inside
            if inside:
                return True
        return False

    def clip_line(self, line: list[tuple[float, float]]) -> list[list[tuple[float, float]]]:
        """Keep the sub-segments inside the union. Every polygon
        edge crossing splits the segment; each piece is kept by
        its midpoint, so endpoints land on the drawn boundary."""
        out: list[list[tuple[float, float]]] = []
        current: list[tuple[float, float]] = []

        def flush() -> None:
            nonlocal current
            if len(current) > 1:
                out.append(current)
            current = []

        for a, b in zip(line, line[1:], strict=False):
            dx, dy = b[0] - a[0], b[1] - a[1]
            cuts = {0.0, 1.0}
            seen: set[tuple[tuple[float, float], tuple[float, float]]] = set()
            for cx in range(
                int(min(a[0], b[0]) // self.cell), int(max(a[0], b[0]) // self.cell) + 1
            ):
                for cy in range(
                    int(min(a[1], b[1]) // self.cell), int(max(a[1], b[1]) // self.cell) + 1
                ):
                    for edge in self.edge_grid.get((cx, cy), []):
                        if edge in seen:
                            continue
                        seen.add(edge)
                        (x1, y1), (x2, y2) = edge
                        ex, ey = x2 - x1, y2 - y1
                        denom = dx * ey - dy * ex
                        if denom == 0:
                            continue
                        t = ((x1 - a[0]) * ey - (y1 - a[1]) * ex) / denom
                        u = ((x1 - a[0]) * dy - (y1 - a[1]) * dx) / denom
                        if 0.0 < t < 1.0 and 0.0 <= u <= 1.0:
                            cuts.add(t)
            ordered = sorted(cuts)
            for t0, t1 in zip(ordered, ordered[1:], strict=False):
                if t1 - t0 < 1e-9:
                    continue
                mid = (a[0] + dx * (t0 + t1) / 2, a[1] + dy * (t0 + t1) / 2)
                if not self.contains(mid):
                    flush()
                    continue
                start = (a[0] + dx * t0, a[1] + dy * t0)
                end = (a[0] + dx * t1, a[1] + dy * t1)
                if (
                    current
                    and math.hypot(current[-1][0] - start[0], current[-1][1] - start[1]) < 1e-6
                ):
                    current.append(end)
                else:
                    flush()
                    current = [start, end]
        flush()
        return out


def line_path(points: list[tuple[float, float]]) -> str:
    rounded: list[tuple[float, float]] = []
    for x, y in points:
        point = (round(x, 1), round(y, 1))
        if not rounded or point != rounded[-1]:
            rounded.append(point)
    if len(rounded) < 2:
        return ""
    deltas = " ".join(
        f"{num(round(x - px, 1))},{num(round(y - py, 1))}"
        for (x, y), (px, py) in zip(rounded[1:], rounded, strict=False)
    )
    return f"M{num(rounded[0][0])},{num(rounded[0][1])}l{deltas}"


def nearest_on_lines(
    lines: list[list[tuple[float, float]]], target: tuple[float, float]
) -> tuple[tuple[float, float], float]:
    best: tuple[float, float] | None = None
    best_distance = math.inf
    for line in lines:
        for a, b in zip(line, line[1:], strict=False):
            dx, dy = b[0] - a[0], b[1] - a[1]
            length_sq = dx * dx + dy * dy
            t = (
                0.0
                if length_sq == 0
                else max(
                    0.0, min(1.0, ((target[0] - a[0]) * dx + (target[1] - a[1]) * dy) / length_sq)
                )
            )
            point = (a[0] + dx * t, a[1] + dy * t)
            distance = math.hypot(point[0] - target[0], point[1] - target[1])
            if distance < best_distance:
                best, best_distance = point, distance
    if best is None:
        raise SystemExit("shield snap: route has no geometry in the viewBox")
    return best, best_distance


def locality_anchors(scale: float, offset_x: float, offset_y: float) -> list[list]:
    """Largest-polygon centroid per locality, projected. The
    centroid of the largest ring (not the bbox center) keeps
    labels inside irregular counties; tiny independent cities
    anchor on their marker point instead (bbox center)."""
    geojson = json.loads((DATA / "virginia-localities.geojson").read_text("utf-8"))
    slug_by_fips = {row["fips"]: row["slug"] for row in read_localities()}
    map_paths = json.loads((DATA / "map_paths.json").read_text("utf-8"))
    bbox_by_slug = {row[0]: row[2] for row in map_paths["rows"]}
    anchors = []
    for feature in geojson["features"]:
        slug = slug_by_fips[feature["properties"]["geoid"]]
        geometry = feature["geometry"]
        polygons = (
            geometry["coordinates"]
            if geometry["type"] == "MultiPolygon"
            else [geometry["coordinates"]]
        )
        best: tuple[float, float, float] | None = None  # (area, cx, cy) projected
        for polygon in polygons:
            ring = [project(lon, lat) for lon, lat in polygon[0]]
            twice_area = cx = cy = 0.0
            for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=False):
                cross = x1 * y2 - x2 * y1
                twice_area += cross
                cx += (x1 + x2) * cross
                cy += (y1 + y2) * cross
            if twice_area == 0:
                continue
            centroid = (cx / (3 * twice_area), cy / (3 * twice_area))
            if best is None or abs(twice_area) > best[0]:
                best = (abs(twice_area), centroid[0], centroid[1])
        if best is None:
            raise SystemExit(f"label anchor: no polygon area for {slug}")
        x = best[1] * scale + offset_x
        y = best[2] * scale + offset_y
        bbox = bbox_by_slug[slug]
        if bbox[2] - bbox[0] < 9 or bbox[3] - bbox[1] < 9:
            x, y = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
        anchors.append([slug, round(x, 1), round(y, 1)])
    if len(anchors) != 133:
        raise SystemExit(f"label anchors: {len(anchors)} != 133 localities")
    return sorted(anchors)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--cache-dir", type=Path, default=DATA.parent / ".cache" / "raw")
    args = parser.parse_args(argv)

    zip_path = resolve(
        args.cache_dir,
        "census",
        "tl_2025_us_primaryroads.zip",
        [],
        SOURCE_URL,
        args.offline,
    )
    archive = zipfile.ZipFile(io.BytesIO(zip_path.read_bytes()))
    rows = read_dbf(archive.read("tl_2025_us_primaryroads.dbf"))
    shapes = read_shp_polylines(archive.read("tl_2025_us_primaryroads.shp"))
    if len(rows) != len(shapes):
        raise SystemExit(f"dbf/shp row mismatch {len(rows)} vs {len(shapes)}")

    scale, offset_x, offset_y = projection()
    union = DrawnUnion()

    def to_view(lon: float, lat: float) -> tuple[float, float]:
        x, y = project(lon, lat)
        return x * scale + offset_x, y * scale + offset_y

    patterns = {
        "interstate": ("I", re.compile(r"^I- (\d+)$"), INTERSTATE_TOLERANCE),
        "us": ("U", re.compile(r"^US (?:Hwy|Rte) (\d+)$"), US_ROUTE_TOLERANCE),
    }
    payload_routes: dict[str, list[list]] = {}
    route_lines: dict[str, list[list[tuple[float, float]]]] = {}
    counts: dict[str, dict[str, int]] = {}
    for kind, (rttyp, pattern, tolerance) in patterns.items():
        by_route: dict[str, list[list[tuple[float, float]]]] = {}
        source_records = 0
        for row, shape in zip(rows, shapes, strict=True):
            match = pattern.match(row["FULLNAME"])
            if row["RTTYP"] != rttyp or not match:
                continue
            for part in shape:
                line = [to_view(lon, lat) for lon, lat in part]
                xs = [p[0] for p in line]
                ys = [p[1] for p in line]
                if max(xs) < 0 or min(xs) > VIEW_W or max(ys) < 0 or min(ys) > VIEW_H:
                    continue
                clipped = clip_line(line)
                if clipped:
                    source_records += 1
                    by_route.setdefault(match.group(1), []).extend(clipped)
        route_rows = []
        point_count = 0
        for route in sorted(by_route, key=int):
            paths = []
            kept_lines = []
            for line in by_route[route]:
                simplified = simplify_line(line, tolerance)
                for kept in union.clip_line(simplified):
                    point_count += len(kept)
                    path = line_path(kept)
                    if path:
                        paths.append(path)
                        kept_lines.append(kept)
            if not paths:
                continue  # route never enters the drawn geography
            route_rows.append([route, " ".join(paths)])
            if kind == "interstate":
                route_lines[route] = kept_lines
        payload_routes[kind] = route_rows
        counts[kind] = {
            "routes": len(route_rows),
            "source_records_in_view": source_records,
            "simplified_points": point_count,
        }

    shields = []
    for route, anchors in SHIELDS.items():
        lines = route_lines.get(route)
        if not lines:
            raise SystemExit(f"shield route I-{route} has no geometry in the viewBox")
        for lon, lat, tier in anchors:
            point, distance = nearest_on_lines(lines, to_view(lon, lat))
            if distance > 12:
                raise SystemExit(
                    f"shield I-{route} anchor ({lon}, {lat}) snapped "
                    f"{distance:.1f}px from the route; move the anchor"
                )
            shields.append([route, round(point[0], 1), round(point[1], 1), tier])
    shields.sort(key=lambda s: (s[3], int(s[0])))

    anchors = locality_anchors(scale, offset_x, offset_y)
    payload = {
        "description": (
            "Orientation geometry (960x510 viewBox, same Albers projection, "
            "scale, and relative-delta encoding as map_paths.json), generated "
            "by tools/build_roads.py from Census TIGER/Line 2025 primary "
            "roads; do not edit. Interstate and U.S. routes clipped to the "
            "drawn geography (Virginia + ghost ring), shield anchors "
            "snapped to their routes, and locality label anchors "
            "(largest-polygon centroids). Orientation only: "
            "no figure on the site is derived from roads."
        ),
        "view_box": [VIEW_W, VIEW_H],
        "columns": {
            "interstate": ["route", "d"],
            "us": ["route", "d"],
            "shields": ["route", "x", "y", "tier"],
            "labels": ["slug", "x", "y"],
        },
        "interstate": payload_routes["interstate"],
        "us": payload_routes["us"],
        "shields": shields,
        "labels": anchors,
    }
    out = DATA / "road_paths.json"
    out.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
    print(
        f"Wrote data/road_paths.json: {counts['interstate']['routes']} interstate "
        f"routes, {counts['us']['routes']} U.S. routes, {len(shields)} shields, "
        f"{len(anchors)} label anchors, {out.stat().st_size:,} bytes"
    )

    update_fragment(
        "roads",
        {
            "name": "Census TIGER/Line primary roads (interstate/U.S. orientation layer)",
            "url": SOURCE_URL,
            "vintage": "tl_2025_us_primaryroads (TIGER/Line 2025)",
            "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "upstream_bytes": zip_path.stat().st_size,
            "upstream_sha256": sha256_of(zip_path),
            "extract_files": ["data/road_paths.json"],
            "extract_rows": {
                "interstate_routes": counts["interstate"]["routes"],
                "us_routes": counts["us"]["routes"],
                "shields": len(shields),
                "label_anchors": len(anchors),
            },
            "license": "Census Bureau public domain with acknowledgment",
            "notes": (
                "Orientation only; no figure is derived from roads. Interstate "
                "routes are RTTYP I with plain I-<number> names (business/HOV "
                "variants excluded); U.S. routes RTTYP U; named duplicates "
                "(RTTYP M) and state routes are not shipped. Clipped to the "
                "drawn geography (Virginia + ghost ring; corridors cross the "
                "ring and end at its edge), simplified "
                f"at {INTERSTATE_TOLERANCE}px (interstate) / "
                f"{US_ROUTE_TOLERANCE}px (U.S.) Douglas-Peucker in viewBox "
                "pixels. Shield anchors are curated lon/lat snapped to the "
                "route at build time (fail loud past 12px). Locality label "
                "anchors are largest-polygon centroids from "
                "virginia-localities.geojson. Lazy-loaded by the page, "
                "default on, toggleable; not in the initial payload."
            ),
            "checker_baseline": {
                "interstate_routes": counts["interstate"]["routes"],
                "us_routes": counts["us"]["routes"],
                "shields": len(shields),
                "view_box": [VIEW_W, VIEW_H],
            },
        },
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
