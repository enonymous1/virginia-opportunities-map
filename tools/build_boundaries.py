#!/usr/bin/env python3
"""Build ghost-ring geometry (data/ghost_paths.json).

Source: U.S. Census Bureau cartographic boundary file
cb_2025_us_county_500k (1:500,000, shoreline-clipped), the same file
the sibling maps' Virginia geojson came from. Adjacency is recomputed
from the shapefile: a ghost county shares at least one boundary
segment with a Virginia locality. The result is asserted equal to
crosswalks.GHOST_COUNTIES (45 counties: DC 1, MD 7, WV 13, NC 15,
TN 5, KY 4); drift fails loud.

Projection: the sibling Virginia-tuned Albers equal-area into the
960x510 viewBox (standard parallels 37/39.5, origin 37.8, central
meridian -78.5, pad 12), with scale/offset derived from
data/virginia-localities.geojson exactly as the map_paths generator
derives it. Regenerated Virginia bounding boxes are checked against
data/map_paths.json (max error reported in the metadata fragment;
0.00 expected) so ghost paths align pixel-for-pixel with VA paths.
Rings are Douglas-Peucker simplified at the same 0.0015-degree
tolerance as the Virginia geojson, paths emitted as relative deltas
of 1-decimal rounded points, same encoding as map_paths.json.

Usage:
    python3 tools/build_boundaries.py [--offline] [--cache-dir DIR]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import struct
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crosswalks import (  # noqa: E402
    DATA,
    GHOST_COUNTIES,
    read_localities,
    resolve,
    sha256_of,
    update_fragment,
)

SOURCE_URL = "https://www2.census.gov/geo/tiger/GENZ2025/shp/cb_2025_us_county_500k.zip"
NEIGHBOR_STATES = {"11": "DC", "24": "MD", "54": "WV", "37": "NC", "47": "TN", "21": "KY"}
TOLERANCE = 0.0015
VIEW_W, VIEW_H, PAD = 960, 510, 12

_DEG = math.pi / 180
_PHI1, _PHI2, _PHI0, _LAMBDA0 = 37.0 * _DEG, 39.5 * _DEG, 37.8 * _DEG, -78.5 * _DEG
_N = 0.5 * (math.sin(_PHI1) + math.sin(_PHI2))
_C = math.cos(_PHI1) ** 2 + 2 * _N * math.sin(_PHI1)


def _rho(phi: float) -> float:
    return math.sqrt(_C - 2 * _N * math.sin(phi)) / _N


_RHO0 = _rho(_PHI0)


def project(lon: float, lat: float) -> tuple[float, float]:
    rho = _rho(lat * _DEG)
    theta = _N * (lon * _DEG - _LAMBDA0)
    return rho * math.sin(theta), -(_RHO0 - rho * math.cos(theta))


def read_dbf(data: bytes) -> list[dict[str, str]]:
    record_count, header_len, record_len = struct.unpack("<IHH", data[4:12])
    fields, offset = [], 32
    while data[offset] != 0x0D:
        name = data[offset : offset + 11].split(b"\0")[0].decode("ascii")
        fields.append((name, data[offset + 16]))
        offset += 32
    rows = []
    for i in range(record_count):
        record = data[header_len + i * record_len : header_len + (i + 1) * record_len]
        pos, row = 1, {}
        for name, length in fields:
            row[name] = record[pos : pos + length].decode("utf-8", "replace").strip()
            pos += length
        rows.append(row)
    return rows


def read_shp_polygons(data: bytes) -> list[list[list[tuple[float, float]]]]:
    if struct.unpack(">i", data[0:4])[0] != 9994:
        raise ValueError("not a shapefile (bad file code)")
    records, pos = [], 100
    while pos < len(data):
        _rec, content_words = struct.unpack(">2i", data[pos : pos + 8])
        content = data[pos + 8 : pos + 8 + content_words * 2]
        shape_type = struct.unpack("<i", content[0:4])[0]
        if shape_type == 0:
            records.append([])
        elif shape_type == 5:
            num_parts, num_points = struct.unpack("<2i", content[36:44])
            starts = list(struct.unpack(f"<{num_parts}i", content[44 : 44 + 4 * num_parts]))
            base = 44 + 4 * num_parts
            points = [
                struct.unpack("<2d", content[base + 16 * i : base + 16 * (i + 1)])
                for i in range(num_points)
            ]
            rings = []
            for j, start in enumerate(starts):
                end = starts[j + 1] if j + 1 < num_parts else num_points
                rings.append(points[start:end])
            records.append(rings)
        else:
            raise ValueError(f"unsupported shape type {shape_type}")
        pos += 8 + content_words * 2
    return records


def simplify_ring(ring: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    """Douglas-Peucker simplification of a closed ring (sibling method)."""
    if len(ring) <= 4 or tolerance <= 0:
        return ring
    points = ring[:-1] if ring[0] == ring[-1] else list(ring)
    if len(points) <= 3:
        return ring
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
                distance = ((x - x1) ** 2 + (y - y1) ** 2) ** 0.5
            else:
                distance = abs(dy * x - dx * y + x2 * y1 - y2 * x1) / length_sq**0.5
            if distance > worst_distance:
                worst_index, worst_distance = i, distance
        if worst_index >= 0:
            keep[worst_index] = True
            stack.append((first, worst_index))
            stack.append((worst_index, last))
    simplified = [p for p, kept in zip(points, keep, strict=True) if kept]
    if len(simplified) < 3:
        return ring
    simplified.append(simplified[0])
    return simplified


def segments(rings: list[list[tuple[float, float]]]) -> set:
    out = set()
    for ring in rings:
        pts = [(round(x, 6), round(y, 6)) for x, y in ring]
        for a, b in zip(pts, pts[1:], strict=False):
            if a != b:
                out.add((a, b) if a < b else (b, a))
    return out


def num(value: float) -> str:
    text = f"{value:.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    if text.startswith("0."):
        text = text[1:]
    elif text.startswith("-0."):
        text = "-" + text[2:]
    return "0" if text in ("-0", "") else text


def ring_path(points: list[tuple[float, float]]) -> str:
    parts = [f"M{num(points[0][0])},{num(points[0][1])}l"]
    deltas = [
        f"{num(round(x - px, 1))},{num(round(y - py, 1))}"
        for (x, y), (px, py) in zip(points[1:], points, strict=False)
    ]
    parts.append(" ".join(deltas))
    parts.append("Z")
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--cache-dir", type=Path, default=DATA.parent / ".cache" / "raw")
    args = parser.parse_args(argv)

    zip_path = resolve(
        args.cache_dir,
        "census",
        "cb_2025_us_county_500k.zip",
        [],
        SOURCE_URL,
        args.offline,
    )
    archive = zipfile.ZipFile(io.BytesIO(zip_path.read_bytes()))
    rows = read_dbf(archive.read("cb_2025_us_county_500k.dbf"))
    shapes = read_shp_polygons(archive.read("cb_2025_us_county_500k.shp"))
    if len(rows) != len(shapes):
        raise SystemExit(f"dbf/shp row mismatch {len(rows)} vs {len(shapes)}")
    by_geoid = {row["GEOID"]: (row, shape) for row, shape in zip(rows, shapes, strict=True)}

    # Adjacency recomputation -> assert equals the canonical ghost list.
    va_segments: set = set()
    for row, shape in zip(rows, shapes, strict=True):
        if row["STATEFP"] == "51":
            va_segments |= segments(shape)
    adjacent = sorted(
        row["GEOID"]
        for row, shape in zip(rows, shapes, strict=True)
        if row["STATEFP"] in NEIGHBOR_STATES and segments(shape) & va_segments
    )
    expected = sorted(fips for fips, _n, _s in GHOST_COUNTIES)
    if adjacent != expected:
        raise SystemExit(f"ghost adjacency drift: {adjacent} != {expected}")

    # Scale/offset from the Virginia geojson, exactly as map_paths does.
    geojson = json.loads((DATA / "virginia-localities.geojson").read_text("utf-8"))
    slug_by_fips = {row["fips"]: row["slug"] for row in read_localities()}

    def rings_of(geometry: dict) -> list:
        polygons = (
            geometry["coordinates"]
            if geometry["type"] == "MultiPolygon"
            else [geometry["coordinates"]]
        )
        return [ring for polygon in polygons for ring in polygon]

    min_x = min_y = math.inf
    max_x = max_y = -math.inf
    va_projected: dict[str, list] = {}
    for feature in geojson["features"]:
        rings = [[project(lon, lat) for lon, lat in ring] for ring in rings_of(feature["geometry"])]
        va_projected[feature["properties"]["geoid"]] = rings
        for ring in rings:
            for x, y in ring:
                min_x, max_x = min(min_x, x), max(max_x, x)
                min_y, max_y = min(min_y, y), max(max_y, y)
    scale = min((VIEW_W - PAD * 2) / (max_x - min_x), (VIEW_H - PAD * 2) / (max_y - min_y))
    offset_x = (VIEW_W - (max_x - min_x) * scale) / 2 - min_x * scale
    offset_y = (VIEW_H - (max_y - min_y) * scale) / 2 - min_y * scale

    def to_path(rings_lonlat: list) -> tuple[str, list[float]]:
        parts, bbox = [], [math.inf, math.inf, -math.inf, -math.inf]
        for ring in rings_lonlat:
            projected = [project(lon, lat) for lon, lat in ring]
            for x, y in projected:
                bx, by = x * scale + offset_x, y * scale + offset_y
                bbox[0], bbox[2] = min(bbox[0], bx), max(bbox[2], bx)
                bbox[1], bbox[3] = min(bbox[1], by), max(bbox[3], by)
            points = [
                (round(x * scale + offset_x, 1), round(y * scale + offset_y, 1))
                for x, y in projected
            ]
            if len(points) > 1 and points[-1] == points[0]:
                points = points[:-1]
            if len(points) >= 3:
                parts.append(ring_path(points))
        return " ".join(parts), [round(v, 2) for v in bbox]

    # Verify alignment: regenerated VA bboxes vs shipped map_paths.json.
    map_paths = json.loads((DATA / "map_paths.json").read_text("utf-8"))
    shipped = {row[0]: row[2] for row in map_paths["rows"]}
    max_error = 0.0
    for geoid, rings in va_projected.items():
        bbox = [math.inf, math.inf, -math.inf, -math.inf]
        for ring in rings:
            for x, y in ring:
                bx, by = x * scale + offset_x, y * scale + offset_y
                bbox[0], bbox[2] = min(bbox[0], bx), max(bbox[2], bx)
                bbox[1], bbox[3] = min(bbox[1], by), max(bbox[3], by)
        for got, want in zip(bbox, shipped[slug_by_fips[geoid]], strict=True):
            max_error = max(max_error, abs(round(got, 2) - want))
    if max_error > 0.01:
        raise SystemExit(f"projection does not reproduce map_paths (err {max_error})")

    ghost_rows = []
    for fips, name, state in GHOST_COUNTIES:
        row, shape = by_geoid[fips]
        if row["NAMELSAD"] != name or NEIGHBOR_STATES[row["STATEFP"]] != state:
            raise SystemExit(f"ghost identity mismatch {fips}: {row}")
        simplified = [simplify_ring(ring, TOLERANCE) for ring in shape]
        path, bbox = to_path(simplified)
        ghost_rows.append([fips, name, state, path, bbox])

    payload = {
        "description": (
            "Ghost neighbor ring SVG paths (960x510 viewBox, same Albers "
            "projection, scale, and relative-delta encoding as map_paths.json), "
            "generated by tools/build_boundaries.py from Census "
            "cb_2025_us_county_500k; do not edit. Counties sharing a boundary "
            "segment with Virginia; context only, outside Virginia."
        ),
        "view_box": [VIEW_W, VIEW_H],
        "columns": ["fips", "name", "state", "d", "bbox"],
        "rows": ghost_rows,
    }
    out = DATA / "ghost_paths.json"
    out.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")
    print(
        f"Wrote data/ghost_paths.json: {len(ghost_rows)} ghost counties, "
        f"{out.stat().st_size:,} bytes, VA bbox max error {max_error:.2f}px"
    )

    # Region/locality sanity used by the fragment baseline.
    with (DATA / "localities.csv").open(newline="", encoding="utf-8") as handle:
        locality_count = len(list(csv.DictReader(handle)))
    update_fragment(
        "boundaries",
        {
            "name": "Census cartographic boundary counties (ghost ring geometry)",
            "url": SOURCE_URL,
            "vintage": "cb_2025_us_county_500k (2025, 1:500,000)",
            "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "upstream_bytes": zip_path.stat().st_size,
            "upstream_sha256": sha256_of(zip_path),
            "extract_files": ["data/ghost_paths.json"],
            "extract_rows": {"ghost_paths": len(ghost_rows)},
            "license": "Census Bureau public domain with acknowledgment",
            "notes": (
                "Adjacency = shared boundary segment with a Virginia locality in "
                "this file (water boundaries included as drawn; e.g. Charles/"
                "Prince George's MD across the Potomac). Projection: sibling "
                "Albers (37/39.5 parallels, origin 37.8, meridian -78.5), scale/"
                "offset derived from virginia-localities.geojson; regenerated VA "
                f"bboxes match map_paths.json with max error {max_error:.2f}px. "
                f"Simplify tolerance {TOLERANCE} deg, same as Virginia geojson."
            ),
            "checker_baseline": {
                "ghost_counties": len(ghost_rows),
                "va_localities": locality_count,
                "va_bbox_max_error_px": max_error,
                "view_box": [VIEW_W, VIEW_H],
            },
        },
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
