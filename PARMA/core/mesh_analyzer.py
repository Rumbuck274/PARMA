"""Pure-stdlib external mesh (STL / OBJ) geometric analyser for Mesh-to-Solid rebuilds.

Parses external Binary STL, ASCII STL, and Wavefront OBJ files with zero external
dependencies, extracts compact metric engineering measurements (bounding box,
volume, surface area, watertightness, dominant planar levels, cylindrical holes
and bosses, and Z cross-section slices), and formats a structured summary that an
AI provider can use to rebuild the mesh into a native parametric Fusion solid.
"""

from __future__ import annotations

import math
import struct
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Conversion multipliers from common CAD/3D-printing mesh units into metric millimetres.
UNIT_TO_MM: Dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": 25.4,
}

# Safety cap so extremely dense high-poly sculpts do not exhaust memory or stall Fusion.
MAX_TRIANGLES_TO_PARSE = 250_000

Vec3 = Tuple[float, float, float]
Triangle = Tuple[Vec3, Vec3, Vec3]


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _length(v: Vec3) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _quantise_vertex(v: Vec3, scale: float = 1000.0) -> Tuple[int, int, int]:
    """Quantise a vertex to 0.001 mm grid keys for watertightness/manifold edge checks."""
    return (int(round(v[0] * scale)), int(round(v[1] * scale)), int(round(v[2] * scale)))


def _is_binary_stl(raw_bytes: bytes) -> bool:
    """Reliably distinguish Binary STL from ASCII STL.

    Some binary STL exporters write 'solid ...' inside the 80-byte header, so we
    verify the exact binary byte length (84 + triangle_count * 50) first.
    """
    if len(raw_bytes) < 84:
        return False
    tri_count = struct.unpack_from("<I", raw_bytes, 80)[0]
    expected_size = 84 + tri_count * 50
    if expected_size == len(raw_bytes):
        return True
    # Fallback heuristic: if the first 256 bytes contain NUL bytes, it is binary.
    return b"\x00" in raw_bytes[:256]


def _parse_binary_stl(raw_bytes: bytes, unit_scale: float) -> Tuple[List[Triangle], bool]:
    """Parse a Binary STL buffer into scaled (mm) triangles."""
    if len(raw_bytes) < 84:
        raise ValueError("STL file is too small to contain a valid binary STL header.")
    tri_count = struct.unpack_from("<I", raw_bytes, 80)[0]
    truncated = tri_count > MAX_TRIANGLES_TO_PARSE
    limit = min(tri_count, MAX_TRIANGLES_TO_PARSE)
    triangles: List[Triangle] = []

    offset = 84
    for _ in range(limit):
        if offset + 50 > len(raw_bytes):
            break
        # Layout per triangle: 3 floats normal, 9 floats vertices (v1, v2, v3), 2-byte attr.
        _, _, _, x1, y1, z1, x2, y2, z2, x3, y3, z3 = struct.unpack_from("<12f", raw_bytes, offset)
        triangles.append(
            (
                (x1 * unit_scale, y1 * unit_scale, z1 * unit_scale),
                (x2 * unit_scale, y2 * unit_scale, z2 * unit_scale),
                (x3 * unit_scale, y3 * unit_scale, z3 * unit_scale),
            )
        )
        offset += 50
    return triangles, truncated


def _parse_ascii_stl(text: str, unit_scale: float) -> Tuple[List[Triangle], bool]:
    """Parse an ASCII STL text payload into scaled (mm) triangles."""
    triangles: List[Triangle] = []
    verts: List[Vec3] = []
    truncated = False

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith("vertex "):
            parts = stripped.split()
            if len(parts) >= 4:
                try:
                    verts.append(
                        (
                            float(parts[1]) * unit_scale,
                            float(parts[2]) * unit_scale,
                            float(parts[3]) * unit_scale,
                        )
                    )
                except ValueError:
                    continue
                if len(verts) == 3:
                    triangles.append((verts[0], verts[1], verts[2]))
                    verts = []
                    if len(triangles) >= MAX_TRIANGLES_TO_PARSE:
                        truncated = True
                        break
    return triangles, truncated


def _parse_obj(text: str, unit_scale: float) -> Tuple[List[Triangle], bool]:
    """Parse a Wavefront OBJ file, fan-triangulating quads and n-gon faces."""
    vertices: List[Vec3] = []
    triangles: List[Triangle] = []
    truncated = False

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("v "):
            parts = stripped.split()
            if len(parts) >= 4:
                try:
                    vertices.append(
                        (
                            float(parts[1]) * unit_scale,
                            float(parts[2]) * unit_scale,
                            float(parts[3]) * unit_scale,
                        )
                    )
                except ValueError:
                    continue
        elif stripped.startswith("f "):
            parts = stripped.split()[1:]
            if len(parts) < 3:
                continue
            face_indices: List[int] = []
            for token in parts:
                # OBJ face entries may look like "12", "12/3", "12//4", or "-1".
                raw_idx = token.split("/")[0]
                if not raw_idx:
                    continue
                try:
                    idx = int(raw_idx)
                except ValueError:
                    continue
                resolved = idx - 1 if idx > 0 else len(vertices) + idx
                if 0 <= resolved < len(vertices):
                    face_indices.append(resolved)
            # Fan-triangulate polygons with 3 or more vertices: (0, i, i+1).
            for i in range(1, len(face_indices) - 1):
                triangles.append(
                    (
                        vertices[face_indices[0]],
                        vertices[face_indices[i]],
                        vertices[face_indices[i + 1]],
                    )
                )
                if len(triangles) >= MAX_TRIANGLES_TO_PARSE:
                    truncated = True
                    return triangles, truncated

    return triangles, truncated


def _classify_normal_label(normal: Vec3) -> str:
    """Describe a unit normal vector in plain CAD terms (e.g. '+Z (top)', 'tilted')."""
    nx, ny, nz = normal
    tol = 0.985  # ~10 degrees tolerance for near-axis-aligned faces
    if nz >= tol:
        return "+Z (top)"
    if nz <= -tol:
        return "-Z (bottom)"
    if nx >= tol:
        return "+X (right)"
    if nx <= -tol:
        return "-X (left)"
    if ny >= tol:
        return "+Y (back)"
    if ny <= -tol:
        return "-Y (front)"
    return f"tilted ({nx:.2f}, {ny:.2f}, {nz:.2f})"


def _detect_z_cylindrical_features(
    radial_samples: List[Tuple[Vec3, Vec3, float]],
    total_area: float,
) -> List[Dict[str, Any]]:
    """Detect Z-axis cylindrical walls (holes or bosses) from nearly horizontal triangle normals.

    Uses a lightweight pure-stdlib intersection/centroid heuristic on triangles whose
    normals lie perpendicular to Z (|nz| < 0.08): for each pair of nearby radial
    triangles at the same Z band, their normal rays intersect near the cylinder axis.
    """
    if len(radial_samples) < 6 or total_area <= 0.0:
        return []

    # Bucket radial triangles into coarse 2 mm Z bands to keep clustering fast.
    # For each sample (centroid, normal, area), estimate candidate centres by
    # intersecting normal lines of well-separated angle samples.
    # To stay O(N) on large meshes, cap the number of samples used per analysis.
    step = max(1, len(radial_samples) // 180)
    sampled = radial_samples[::step]

    # Vote for 2D (cx, cy) cylinder centres on a 1 mm quantised grid.
    centre_votes: Dict[Tuple[int, int], List[Tuple[float, float, float, float, float]]] = defaultdict(list)
    n = len(sampled)
    for i in range(n):
        c1, n1, a1 = sampled[i]
        for j in range(i + 1, min(n, i + 25)):
            c2, n2, _ = sampled[j]
            # Require normals to be at least ~20 degrees apart so ray intersection is stable.
            det = n1[0] * n2[1] - n1[1] * n2[0]
            if abs(det) < 0.34:
                continue
            dx = c2[0] - c1[0]
            dy = c2[1] - c1[1]
            # Solve c1 + t * n1 = c2 + s * n2 in the XY plane.
            t = (dx * n2[1] - dy * n2[0]) / det
            cx = c1[0] + t * n1[0]
            cy = c1[1] + t * n1[1]
            r1 = math.hypot(c1[0] - cx, c1[1] - cy)
            r2 = math.hypot(c2[0] - cx, c2[1] - cy)
            # Both triangles must lie at nearly the same radius (within 5% + 0.5 mm).
            if r1 < 0.5 or abs(r1 - r2) > max(0.5, 0.05 * max(r1, r2)):
                continue
            # Outward normal dot (c - centre) > 0 => boss/cylinder; < 0 => hole/cavity.
            outward_sign = (c1[0] - cx) * n1[0] + (c1[1] - cy) * n1[1]
            key = (int(round(cx)), int(round(cy)))
            centre_votes[key].append((cx, cy, (r1 + r2) * 0.5, outward_sign, a1))

    features: List[Dict[str, Any]] = []
    for _, votes in sorted(centre_votes.items(), key=lambda kv: len(kv[1]), reverse=True):
        if len(votes) < 6:
            continue
        avg_cx = sum(v[0] for v in votes) / len(votes)
        avg_cy = sum(v[1] for v in votes) / len(votes)
        # Group votes by quantised radius (1 mm) so concentric inner/outer walls stay distinct.
        radius_buckets: Dict[int, List[Tuple[float, float]]] = defaultdict(list)
        for _, _, r, sign, _ in votes:
            radius_buckets[int(round(r))].append((r, sign))

        for _, r_votes in sorted(radius_buckets.items(), key=lambda kv: len(kv[1]), reverse=True):
            if len(r_votes) < 5:
                continue
            avg_r = sum(rv[0] for rv in r_votes) / len(r_votes)
            avg_sign = sum(rv[1] for rv in r_votes) / len(r_votes)
            kind = "cylinder_or_boss" if avg_sign >= 0 else "hole_or_cavity"
            # Avoid duplicates within 1.5 mm of an already-reported feature.
            duplicate = any(
                abs(f["centre_x_mm"] - avg_cx) < 1.5
                and abs(f["centre_y_mm"] - avg_cy) < 1.5
                and abs(f["diameter_mm"] - avg_r * 2.0) < 2.0
                for f in features
            )
            if not duplicate:
                features.append(
                    {
                        "axis": "Z",
                        "kind": kind,
                        "centre_x_mm": round(avg_cx, 2),
                        "centre_y_mm": round(avg_cy, 2),
                        "diameter_mm": round(avg_r * 2.0, 2),
                        "radius_mm": round(avg_r, 2),
                        "confidence_votes": len(r_votes),
                    }
                )
            if len(features) >= 8:
                return features
    return features


def analyze_triangles(
    triangles: Sequence[Triangle],
    source_name: str = "mesh",
    file_format: str = "stl",
    source_unit: str = "mm",
    truncated: bool = False,
) -> Dict[str, Any]:
    """Compute a compact metric engineering report from a list of 3D triangles (in mm)."""
    if not triangles:
        return {"ok": False, "message": f"Mesh '{source_name}' contains no triangles."}

    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")
    signed_volume_6 = 0.0
    total_area = 0.0
    unique_verts = set()
    edge_counts: Counter = Counter()

    # Cluster planar faces by quantised unit normal + plane offset d = dot(n, v1).
    plane_areas: Dict[Tuple[int, int, int, int], List[Any]] = {}
    z_radial_samples: List[Tuple[Vec3, Vec3, float]] = []

    for v1, v2, v3 in triangles:
        for v in (v1, v2, v3):
            if v[0] < min_x:
                min_x = v[0]
            if v[0] > max_x:
                max_x = v[0]
            if v[1] < min_y:
                min_y = v[1]
            if v[1] > max_y:
                max_y = v[1]
            if v[2] < min_z:
                min_z = v[2]
            if v[2] > max_z:
                max_z = v[2]

        q1, q2, q3 = _quantise_vertex(v1), _quantise_vertex(v2), _quantise_vertex(v3)
        unique_verts.add(q1)
        unique_verts.add(q2)
        unique_verts.add(q3)

        # Track undirected edge usage counts to check whether the mesh is watertight.
        for a, b in ((q1, q2), (q2, q3), (q3, q1)):
            edge_key = (a, b) if a <= b else (b, a)
            edge_counts[edge_key] += 1

        # Signed tetrahedron volume sum: V = (1/6) * sum(dot(v1, cross(v2, v3))).
        signed_volume_6 += _dot(v1, _cross(v2, v3))

        # Face normal and area.
        e1 = _sub(v2, v1)
        e2 = _sub(v3, v1)
        cr = _cross(e1, e2)
        cr_len = _length(cr)
        if cr_len <= 1e-12:
            continue
        area = 0.5 * cr_len
        total_area += area
        normal = (cr[0] / cr_len, cr[1] / cr_len, cr[2] / cr_len)

        # Plane equation: dot(normal, p) = d (rounded to 0.25 mm for clustering).
        d_val = _dot(normal, v1)
        pkey = (
            int(round(normal[0] * 20)),
            int(round(normal[1] * 20)),
            int(round(normal[2] * 20)),
            int(round(d_val * 4)),
        )
        if pkey not in plane_areas:
            plane_areas[pkey] = [area, normal, d_val]
        else:
            plane_areas[pkey][0] += area

        # Collect vertical-wall triangles (normal perpendicular to Z) for cylinder/hole detection.
        if abs(normal[2]) < 0.08:
            centroid = (
                (v1[0] + v2[0] + v3[0]) / 3.0,
                (v1[1] + v2[1] + v3[1]) / 3.0,
                (v1[2] + v2[2] + v3[2]) / 3.0,
            )
            z_radial_samples.append((centroid, normal, area))

    size_x = max_x - min_x
    size_y = max_y - min_y
    size_z = max_z - min_z
    volume_mm3 = abs(signed_volume_6) / 6.0
    open_edges = sum(1 for count in edge_counts.values() if count == 1)
    is_watertight = open_edges == 0 and len(edge_counts) > 0

    # Rank dominant planar faces by area (keep top 10 planes >= 1% of total surface area).
    dominant_planes: List[Dict[str, Any]] = []
    for area, normal, d_val in sorted(plane_areas.values(), key=lambda entry: entry[0], reverse=True):
        pct = (area / total_area * 100.0) if total_area > 0 else 0.0
        if pct < 1.0 and len(dominant_planes) >= 4:
            break
        dominant_planes.append(
            {
                "orientation": _classify_normal_label(normal),
                "plane_offset_mm": round(d_val, 2),
                "area_mm2": round(area, 2),
                "area_percent": round(pct, 1),
            }
        )
        if len(dominant_planes) >= 10:
            break

    # Compute cross-section XY extents at 10%, 50%, and 90% of Z height to reveal steps/tapers.
    z_slices: List[Dict[str, Any]] = []
    if size_z > 0.1:
        band_half = max(0.5, size_z * 0.05)
        for frac in (0.1, 0.5, 0.9):
            z_target = min_z + size_z * frac
            xs: List[float] = []
            ys: List[float] = []
            for v1, v2, v3 in triangles:
                for vx, vy, vz in (v1, v2, v3):
                    if abs(vz - z_target) <= band_half:
                        xs.append(vx)
                        ys.append(vy)
            if xs and ys:
                z_slices.append(
                    {
                        "z_mm": round(z_target, 2),
                        "span_x_mm": round(max(xs) - min(xs), 2),
                        "span_y_mm": round(max(ys) - min(ys), 2),
                    }
                )

    cylindrical_features = _detect_z_cylindrical_features(z_radial_samples, total_area)

    return {
        "ok": True,
        "source_name": source_name,
        "format": file_format,
        "source_unit": source_unit,
        "triangle_count": len(triangles),
        "unique_vertex_count": len(unique_verts),
        "truncated": truncated,
        "is_watertight": is_watertight,
        "open_boundary_edges": open_edges,
        "bounding_box_mm": {
            "min": [round(min_x, 2), round(min_y, 2), round(min_z, 2)],
            "max": [round(max_x, 2), round(max_y, 2), round(max_z, 2)],
            "size_x_mm": round(size_x, 2),
            "size_y_mm": round(size_y, 2),
            "size_z_mm": round(size_z, 2),
            "centre_mm": [
                round((min_x + max_x) * 0.5, 2),
                round((min_y + max_y) * 0.5, 2),
                round((min_z + max_z) * 0.5, 2),
            ],
        },
        "volume_mm3": round(volume_mm3, 2),
        "volume_cm3": round(volume_mm3 / 1000.0, 3),
        "surface_area_mm2": round(total_area, 2),
        "dominant_planes": dominant_planes,
        "cylindrical_features": cylindrical_features,
        "z_cross_sections": z_slices,
        "message": (
            f"Analysed '{source_name}' ({len(triangles)} triangles, "
            f"{round(size_x, 1)} x {round(size_y, 1)} x {round(size_z, 1)} mm, "
            f"{'watertight' if is_watertight else f'{open_edges} open edge(s)'})."
        ),
    }


def analyze_mesh_file(file_path: str, source_unit: str = "mm") -> Dict[str, Any]:
    """Load an external .stl (binary or ASCII) or .obj file and return a geometric report."""
    path = Path(str(file_path or "")).expanduser()
    if not path.exists() or not path.is_file():
        return {"ok": False, "message": f"Mesh file not found: '{path}'."}

    unit_key = str(source_unit or "mm").strip().lower()
    if unit_key not in UNIT_TO_MM:
        return {"ok": False, "message": f"Unsupported mesh unit '{source_unit}'. Use mm, cm, m, or in."}
    unit_scale = UNIT_TO_MM[unit_key]

    suffix = path.suffix.lower()
    raw_bytes = path.read_bytes()
    if not raw_bytes:
        return {"ok": False, "message": f"Mesh file '{path.name}' is empty."}

    if suffix == ".stl":
        if _is_binary_stl(raw_bytes):
            triangles, truncated = _parse_binary_stl(raw_bytes, unit_scale)
            fmt = "binary_stl"
        else:
            triangles, truncated = _parse_ascii_stl(raw_bytes.decode("utf-8", errors="replace"), unit_scale)
            fmt = "ascii_stl"
    elif suffix == ".obj":
        triangles, truncated = _parse_obj(raw_bytes.decode("utf-8", errors="replace"), unit_scale)
        fmt = "obj"
    else:
        return {
            "ok": False,
            "message": f"Unsupported mesh format '{suffix}'. Export as .stl or .obj to analyse and rebuild.",
        }

    return analyze_triangles(
        triangles,
        source_name=path.name,
        file_format=fmt,
        source_unit=unit_key,
        truncated=truncated,
    )


def analyze_fusion_mesh_body(mesh_body: Any) -> Dict[str, Any]:
    """Extract triangles from an active Fusion MeshBody (rootComponent.meshBodies) and analyse it."""
    if mesh_body is None:
        return {"ok": False, "message": "No Fusion mesh body was provided."}

    display_mesh = getattr(mesh_body, "mesh", None) or getattr(mesh_body, "displayMesh", None)
    if display_mesh is None:
        return {"ok": False, "message": "Selected Fusion mesh body does not expose triangle data."}

    coords = list(getattr(display_mesh, "nodeCoordinatesAsDouble", []) or [])
    indices = list(getattr(display_mesh, "nodeIndices", []) or [])
    if not coords or not indices:
        return {"ok": False, "message": "Fusion mesh body contains no triangle coordinates."}

    # Fusion mesh coordinates are in centimetres; multiply by 10.0 to convert to mm.
    triangles: List[Triangle] = []
    truncated = False
    for idx in range(0, len(indices) - 2, 3):
        i1, i2, i3 = indices[idx] * 3, indices[idx + 1] * 3, indices[idx + 2] * 3
        if i1 + 2 >= len(coords) or i2 + 2 >= len(coords) or i3 + 2 >= len(coords):
            continue
        triangles.append(
            (
                (coords[i1] * 10.0, coords[i1 + 1] * 10.0, coords[i1 + 2] * 10.0),
                (coords[i2] * 10.0, coords[i2 + 1] * 10.0, coords[i2 + 2] * 10.0),
                (coords[i3] * 10.0, coords[i3 + 1] * 10.0, coords[i3 + 2] * 10.0),
            )
        )
        if len(triangles) >= MAX_TRIANGLES_TO_PARSE:
            truncated = True
            break

    return analyze_triangles(
        triangles,
        source_name=str(getattr(mesh_body, "name", "Fusion_MeshBody")),
        file_format="fusion_mesh_body",
        source_unit="cm",
        truncated=truncated,
    )


def build_mesh_rebuild_prompt(analysis: Dict[str, Any], user_notes: str = "") -> str:
    """Build a clear, teaching-oriented prompt asking the AI to rebuild the mesh as a parametric solid."""
    name = analysis.get("source_name", "external mesh")
    bbox = analysis.get("bounding_box_mm") or {}
    notes_clause = f"\nAdditional user notes: {user_notes.strip()}" if user_notes.strip() else ""
    return (
        f"Analyse the attached external mesh geometry report for '{name}' "
        f"({bbox.get('size_x_mm', '?')} x {bbox.get('size_y_mm', '?')} x {bbox.get('size_z_mm', '?')} mm) "
        "and propose a clean, step-by-step parametric solid rebuild plan in Autodesk Fusion.\n"
        "- Define named metric User Parameters for the primary overall dimensions, step heights, and hole/boss diameters.\n"
        "- Rebuild the solid using natural timeline features: base sketch -> extrude -> offset/construction planes "
        "for stepped levels -> secondary sketches & cut/join extrudes -> fillets/chamfers last.\n"
        "- Include a short 'explanation' on each step teaching the user why that step is performed."
        f"{notes_clause}"
    )
