"""Spatial Tools: High-value geospatial intelligence and geometric algorithms.

Provides robust vector GIS operations powered by Shapely (GEOS engine), optional
pyproj geodesic/CRS transforms, and Safe Software FME (fmeobjects C-extension).
"""

from __future__ import annotations

import json
import math
import os
import sys
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from fme_mcp.core.schema import MCPToolResponse

MAX_RECURSION_DEPTH = 32
MAX_WKT_BYTES = 2_000_000
MAX_VERTICES = 250_000
WEB_MERCATOR_MAX_LAT = 85.05112878
WGS84_MEAN_RADIUS_M = 6_371_008.8

# ------------------------------------------------------------------------------
# GIS Processing Engines (Shapely & FME)
# ------------------------------------------------------------------------------

try:
    import shapely
    import shapely.geometry
    import shapely.ops
    import shapely.validation
    import shapely.wkt
    from shapely.geometry import GeometryCollection, MultiPoint, mapping, shape

    HAS_SHAPELY = True
except ImportError:
    HAS_SHAPELY = False
    shapely = None  # type: ignore[assignment]


def _get_fmeobjects() -> Any | None:
    """Dynamically load fmeobjects C-extension via validated FMEFormClient / settings.fme_dir."""
    try:
        import fmeobjects  # type: ignore[import-not-found]

        return fmeobjects
    except ImportError:
        pass

    try:
        from fme_mcp.core.config import settings
        from fme_mcp.fme.fme_form_client import fme_form_client

        candidate_dirs: list[str] = []
        if settings.fme_dir:
            candidate_dirs.append(settings.fme_dir)
        client_dir = getattr(fme_form_client, "fme_dir", None)
        if client_dir:
            candidate_dirs.append(str(client_dir))

        for fme_dir in candidate_dirs:
            if fme_dir and os.path.isdir(fme_dir):
                if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
                    os.add_dll_directory(fme_dir)
                py_dir = os.path.join(fme_dir, "python")
                if os.path.isdir(py_dir) and py_dir not in sys.path:
                    sys.path.insert(0, py_dir)
                import fmeobjects  # type: ignore[import-not-found]

                return fmeobjects
    except Exception:
        pass
    return None


def _clean_geojson(val: Any, precision: int = 6, _depth: int = 0) -> Any:
    """Normalize coordinate tuples and numbers into standard JSON-compatible lists."""
    if _depth > MAX_RECURSION_DEPTH:
        raise ValueError(
            f"Geometry nesting exceeds maximum recursion depth ({MAX_RECURSION_DEPTH})"
        )
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        fval = float(val)
        if not math.isfinite(fval):
            raise ValueError("Geometry contains non-finite (NaN/Inf) coordinates")
        return round(fval, precision)
    if isinstance(val, (list, tuple)):
        return [_clean_geojson(x, precision, _depth + 1) for x in val]
    if isinstance(val, dict):
        return {k: _clean_geojson(v, precision, _depth + 1) for k, v in val.items()}
    return val


def _count_coords_list(coords: Any, _depth: int = 0) -> int:
    """Helper to count coordinates recursively in nested lists with depth protection."""
    if _depth > MAX_RECURSION_DEPTH:
        raise ValueError(
            f"Coordinate nesting exceeds maximum recursion depth ({MAX_RECURSION_DEPTH})"
        )
    if isinstance(coords, (list, tuple)):
        if len(coords) == 0:
            return 0
        if isinstance(coords[0], (int, float)) and not isinstance(coords[0], bool):
            return 1
        return sum(_count_coords_list(c, _depth + 1) for c in coords)
    return 0


def _count_vertices(geom: Any, _depth: int = 0) -> int:
    """Count the total number of coordinate positions in a geometry."""
    if _depth > MAX_RECURSION_DEPTH:
        raise ValueError(
            f"Geometry nesting exceeds maximum recursion depth ({MAX_RECURSION_DEPTH})"
        )
    if HAS_SHAPELY and hasattr(geom, "geom_type"):
        try:
            return int(shapely.get_num_coordinates(geom))
        except Exception:
            pass
    if isinstance(geom, dict):
        g_type = geom.get("type")
        if g_type == "Feature":
            inner = geom.get("geometry")
            return _count_vertices(inner, _depth + 1) if inner is not None else 0
        if g_type == "FeatureCollection":
            return sum(_count_vertices(f, _depth + 1) for f in (geom.get("features") or []))
        if g_type == "GeometryCollection":
            return sum(_count_vertices(g, _depth + 1) for g in (geom.get("geometries") or []))
        return _count_coords_list(geom.get("coordinates"), _depth + 1)
    if isinstance(geom, (list, tuple)):
        return _count_coords_list(geom, _depth + 1)
    return 0


def _parse_geometry(geom: Any, _depth: int = 0) -> Any:
    """Parse geometry from GeoJSON dict, Feature/FeatureCollection, WKT string, or Shapely geometry."""
    if _depth > MAX_RECURSION_DEPTH:
        raise ValueError(
            f"Geometry nesting exceeds maximum recursion depth ({MAX_RECURSION_DEPTH})"
        )

    if HAS_SHAPELY and hasattr(geom, "geom_type"):
        if _count_vertices(geom) > MAX_VERTICES:
            raise ValueError(f"Geometry exceeds maximum vertex limit ({MAX_VERTICES})")
        return geom

    if isinstance(geom, str):
        if len(geom.encode("utf-8")) > MAX_WKT_BYTES:
            raise ValueError(f"Geometry string exceeds maximum byte limit ({MAX_WKT_BYTES})")
        trimmed = geom.strip()
        if not trimmed:
            raise ValueError("Geometry string is empty")
        if trimmed.startswith("{"):
            try:
                parsed_json = json.loads(trimmed)
            except Exception as e:
                raise ValueError(f"Invalid GeoJSON string: {e}") from e
            if not isinstance(parsed_json, dict):
                raise ValueError("GeoJSON string must decode to a JSON object")
            return _parse_geometry(parsed_json, _depth + 1)
        if trimmed.startswith("["):
            raise ValueError("JSON array strings are not valid GeoJSON or WKT geometries")
        if trimmed.upper().startswith("SRID="):
            raise ValueError("EWKT (SRID=...) is not supported; provide OGC WKT or GeoJSON")
        if not HAS_SHAPELY:
            raise ValueError("Shapely is required for WKT geometry parsing")
        try:
            loaded = shapely.wkt.loads(trimmed)
        except Exception as e:
            raise ValueError(f"Invalid WKT geometry: {e}") from e
        if _count_vertices(loaded) > MAX_VERTICES:
            raise ValueError(f"Geometry exceeds maximum vertex limit ({MAX_VERTICES})")
        return loaded

    if isinstance(geom, dict):
        g_type = geom.get("type")
        if g_type == "Feature":
            inner = geom.get("geometry")
            if inner is None:
                return (
                    GeometryCollection()
                    if HAS_SHAPELY
                    else {"type": "GeometryCollection", "geometries": []}
                )
            return _parse_geometry(inner, _depth + 1)

        if g_type == "FeatureCollection":
            features = geom.get("features")
            if not isinstance(features, list) or not features:
                raise ValueError("FeatureCollection contains no features")
            parsed_parts: list[Any] = []
            for feat in features:
                if not isinstance(feat, dict):
                    raise ValueError("FeatureCollection element must be a Feature object")
                inner = feat.get("geometry")
                if inner is not None:
                    parsed_parts.append(_parse_geometry(inner, _depth + 1))
            if not HAS_SHAPELY:
                return {"type": "GeometryCollection", "geometries": parsed_parts}
            if not parsed_parts:
                return GeometryCollection()
            combined = (
                parsed_parts[0] if len(parsed_parts) == 1 else GeometryCollection(parsed_parts)
            )
            if _count_vertices(combined) > MAX_VERTICES:
                raise ValueError(f"Geometry exceeds maximum vertex limit ({MAX_VERTICES})")
            return combined

        if not HAS_SHAPELY:
            if _count_vertices(geom) > MAX_VERTICES:
                raise ValueError(f"Geometry exceeds maximum vertex limit ({MAX_VERTICES})")
            return geom
        try:
            shp = shape(geom)
        except Exception as e:
            raise ValueError(f"Failed to parse GeoJSON geometry: {e}") from e
        if _count_vertices(shp) > MAX_VERTICES:
            raise ValueError(f"Geometry exceeds maximum vertex limit ({MAX_VERTICES})")
        return shp

    if isinstance(geom, (list, tuple)):
        if _count_coords_list(geom, _depth + 1) > MAX_VERTICES:
            raise ValueError(f"Geometry exceeds maximum vertex limit ({MAX_VERTICES})")
        if HAS_SHAPELY:
            try:
                return MultiPoint(geom)
            except Exception as e:
                raise ValueError(f"Failed to parse coordinate list as geometry: {e}") from e
        return geom

    raise ValueError(f"Unsupported geometry format: {type(geom)}")


def _extract_bounding_box(geom_or_coords: Any) -> tuple[float, float, float, float]:
    """Extract (minx, miny, maxx, maxy) from various geometry representations."""
    if HAS_SHAPELY and hasattr(geom_or_coords, "bounds"):
        if getattr(geom_or_coords, "is_empty", False):
            raise ValueError("Cannot compute bounding box of an empty geometry")
        b = geom_or_coords.bounds
        vals = (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
        if not all(math.isfinite(v) for v in vals):
            raise ValueError("Bounding box contains non-finite coordinates")
        return vals

    if (
        isinstance(geom_or_coords, (list, tuple))
        and len(geom_or_coords) == 4
        and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in geom_or_coords)
    ):
        minx, miny, maxx, maxy = (float(x) for x in geom_or_coords)
        if not all(math.isfinite(v) for v in (minx, miny, maxx, maxy)):
            raise ValueError("Bounding box contains non-finite coordinates")
        return min(minx, maxx), min(miny, maxy), max(minx, maxx), max(miny, maxy)

    coords: list[tuple[float, float]] = []

    def _collect(obj: Any, _depth: int = 0) -> None:
        if _depth > MAX_RECURSION_DEPTH:
            raise ValueError(
                f"Coordinate nesting exceeds maximum recursion depth ({MAX_RECURSION_DEPTH})"
            )
        if len(coords) > MAX_VERTICES:
            raise ValueError(f"Geometry exceeds maximum vertex limit ({MAX_VERTICES})")
        if isinstance(obj, dict):
            g_type = obj.get("type")
            if g_type == "Feature":
                inner = obj.get("geometry")
                if inner is not None:
                    _collect(inner, _depth + 1)
            elif g_type == "FeatureCollection":
                for f in obj.get("features") or []:
                    _collect(f, _depth + 1)
            elif g_type == "GeometryCollection":
                for g in obj.get("geometries") or []:
                    _collect(g, _depth + 1)
            else:
                _collect(obj.get("coordinates", []), _depth + 1)
        elif isinstance(obj, (list, tuple)):
            if (
                len(obj) >= 2
                and isinstance(obj[0], (int, float))
                and not isinstance(obj[0], bool)
                and isinstance(obj[1], (int, float))
                and not isinstance(obj[1], bool)
            ):
                x_val, y_val = float(obj[0]), float(obj[1])
                if not (math.isfinite(x_val) and math.isfinite(y_val)):
                    raise ValueError("Coordinate contains non-finite values")
                coords.append((x_val, y_val))
            else:
                for item in obj:
                    _collect(item, _depth + 1)

    _collect(geom_or_coords)
    if not coords:
        raise ValueError("No coordinates found to compute bounding box")

    minx = min(pt[0] for pt in coords)
    miny = min(pt[1] for pt in coords)
    maxx = max(pt[0] for pt in coords)
    maxy = max(pt[1] for pt in coords)
    return minx, miny, maxx, maxy


def _looks_like_wgs84_bounds(minx: float, miny: float, maxx: float, maxy: float) -> bool:
    """Return True if bounds fall within WGS84 lon/lat degree ranges."""
    return (
        all(math.isfinite(v) for v in (minx, miny, maxx, maxy))
        and -180.0 <= minx <= maxx <= 180.0
        and -90.0 <= miny <= maxy <= 90.0
    )


def _haversine_distance_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Compute great-circle distance in metres between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    return 2.0 * WGS84_MEAN_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def _spherical_ring_area_m2(coords: Sequence[tuple[float, ...]]) -> float:
    """Compute approximate spherical polygon ring area in square metres."""
    if len(coords) < 3:
        return 0.0
    total = 0.0
    n = len(coords)
    for i in range(n):
        lon1, lat1 = coords[i][0], coords[i][1]
        lon2, lat2 = coords[(i + 1) % n][0], coords[(i + 1) % n][1]
        total += math.radians(lon2 - lon1) * (
            2.0 + math.sin(math.radians(lat1)) + math.sin(math.radians(lat2))
        )
    return abs(total) * (WGS84_MEAN_RADIUS_M**2) / 2.0


def _ring_length_m(coords: Sequence[tuple[float, ...]]) -> float:
    """Compute spherical polyline length in metres."""
    if len(coords) < 2:
        return 0.0
    return sum(
        _haversine_distance_m(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1])
        for i in range(len(coords) - 1)
    )


def _compute_geodesic_metrics(geom: Any) -> tuple[float, float]:
    """Compute approximate WGS84 geodesic (area_m2, length_m) for a Shapely geometry."""
    if not HAS_SHAPELY or getattr(geom, "is_empty", True):
        return 0.0, 0.0

    try:
        from pyproj import Geod  # type: ignore[import-not-found]

        geod = Geod(ellps="WGS84")
        area_m2, perim_m = geod.geometry_area_perimeter(geom)
        return round(abs(float(area_m2)), 3), round(abs(float(perim_m)), 3)
    except ImportError:
        pass
    except Exception:
        pass

    g_type = geom.geom_type
    if g_type in ("Point", "MultiPoint"):
        return 0.0, 0.0
    if g_type == "LineString":
        return 0.0, round(_ring_length_m(list(geom.coords)), 3)
    if g_type == "MultiLineString":
        return 0.0, round(sum(_ring_length_m(list(ln.coords)) for ln in geom.geoms), 3)
    if g_type == "Polygon":
        ext_coords = list(geom.exterior.coords)
        area = _spherical_ring_area_m2(ext_coords)
        length = _ring_length_m(ext_coords)
        for interior in geom.interiors:
            int_coords = list(interior.coords)
            area -= _spherical_ring_area_m2(int_coords)
            length += _ring_length_m(int_coords)
        return round(max(0.0, area), 3), round(length, 3)
    if g_type in ("MultiPolygon", "GeometryCollection"):
        total_area = 0.0
        total_len = 0.0
        for part in geom.geoms:
            a, ln = _compute_geodesic_metrics(part)
            total_area += a
            total_len += ln
        return round(total_area, 3), round(total_len, 3)
    return 0.0, 0.0


def _evaluate_crs_and_geodesic(
    geom: Any, crs: str | None
) -> tuple[str | None, str, float | None, float | None, list[str]]:
    """Determine CRS units, compute optional geodesic metrics, and emit planar warnings."""
    warnings: list[str] = []
    if geom is None or getattr(geom, "is_empty", True):
        return crs, "planar_crs_units", None, None, warnings

    b = geom.bounds
    is_wgs84 = (crs is not None and "4326" in crs.upper()) or (
        crs is None and _looks_like_wgs84_bounds(b[0], b[1], b[2], b[3])
    )
    if is_wgs84:
        geo_area, geo_len = _compute_geodesic_metrics(geom)
        warnings.append(
            "Planar area/length are computed in CRS units (degrees if EPSG:4326); "
            "use geodesic_area_m2 / geodesic_length_m for metric measurements."
        )
        return crs or "EPSG:4326 (inferred)", "degrees_planar", geo_area, geo_len, warnings

    return crs, "planar_crs_units", None, None, warnings


# ------------------------------------------------------------------------------
# Pydantic Schemas
# ------------------------------------------------------------------------------


class GISIntersectionRequest(BaseModel):
    """Input parameters for GIS intersection operation."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    geom1: dict[str, Any] | str = Field(
        ..., description="First geometry as GeoJSON dict, Feature dict, or WKT string"
    )
    geom2: dict[str, Any] | str = Field(
        ..., description="Second geometry as GeoJSON dict, Feature dict, or WKT string"
    )
    engine: str = Field(
        default="auto", description="Processing engine: 'auto', 'shapely', or 'fme'"
    )
    crs: str | None = Field(
        default=None, description="Optional CRS identifier (e.g. 'EPSG:4326', 'EPSG:2154')"
    )


class GISIntersectionResult(BaseModel):
    """Output payload for GIS intersection operation."""

    intersects: bool = Field(..., description="Whether the two geometries intersect")
    is_empty: bool = Field(..., description="Whether the resulting intersection is empty")
    geometry: dict[str, Any] | None = Field(
        None, description="GeoJSON geometry of the intersection"
    )
    geometry_type: str | None = Field(
        None, description="Geometry type name (e.g. Polygon, MultiPolygon)"
    )
    area: float | None = Field(None, description="Planar area of the intersection in CRS units")
    length: float | None = Field(None, description="Planar perimeter or length in CRS units")
    geodesic_area_m2: float | None = Field(
        None, description="Approximate WGS84 geodesic area in square metres (if geographic)"
    )
    geodesic_length_m: float | None = Field(
        None, description="Approximate WGS84 geodesic perimeter/length in metres (if geographic)"
    )
    crs: str | None = Field(None, description="CRS used or inferred")
    units: str = Field(default="planar_crs_units", description="Units of planar area/length")
    engine_used: str = Field(..., description="The GIS engine that computed the result")


class GISDifferenceRequest(BaseModel):
    """Input parameters for GIS difference operation (geom1 - geom2)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    geom1: dict[str, Any] | str = Field(
        ..., description="Base geometry as GeoJSON dict, Feature dict, or WKT string"
    )
    geom2: dict[str, Any] | str = Field(
        ..., description="Geometry to subtract as GeoJSON dict, Feature dict, or WKT string"
    )
    engine: str = Field(
        default="auto", description="Processing engine: 'auto', 'shapely', or 'fme'"
    )
    crs: str | None = Field(
        default=None, description="Optional CRS identifier (e.g. 'EPSG:4326', 'EPSG:2154')"
    )


class GISDifferenceResult(BaseModel):
    """Output payload for GIS difference operation."""

    is_empty: bool = Field(..., description="Whether the resulting difference is empty")
    geometry: dict[str, Any] | None = Field(None, description="GeoJSON geometry of the difference")
    geometry_type: str | None = Field(None, description="Geometry type name")
    area: float | None = Field(None, description="Planar area of the difference in CRS units")
    length: float | None = Field(None, description="Planar perimeter or length in CRS units")
    geodesic_area_m2: float | None = Field(
        None, description="Approximate WGS84 geodesic area in square metres (if geographic)"
    )
    geodesic_length_m: float | None = Field(
        None, description="Approximate WGS84 geodesic perimeter/length in metres (if geographic)"
    )
    crs: str | None = Field(None, description="CRS used or inferred")
    units: str = Field(default="planar_crs_units", description="Units of planar area/length")
    engine_used: str = Field(..., description="The GIS engine that computed the result")


class GISSimplifyRequest(BaseModel):
    """Input parameters for GIS geometry simplification."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    geometry: dict[str, Any] | str = Field(
        ..., description="Input geometry as GeoJSON dict, Feature dict, or WKT string"
    )
    tolerance: float = Field(
        default=0.01, ge=0.0, description="Simplification distance tolerance (epsilon)"
    )
    preserve_topology: bool = Field(
        default=True, description="Preserve valid topology and avoid self-intersections"
    )
    engine: str = Field(
        default="auto", description="Processing engine: 'auto', 'shapely', or 'fme'"
    )


class GISSimplifyResult(BaseModel):
    """Output payload for GIS geometry simplification."""

    geometry: dict[str, Any] | None = Field(..., description="Simplified GeoJSON geometry")
    geometry_type: str | None = Field(None, description="Geometry type name")
    original_vertices: int = Field(..., description="Number of vertices in the original geometry")
    simplified_vertices: int = Field(
        ..., description="Number of vertices in the simplified geometry"
    )
    reduction_ratio: float = Field(
        ..., description="Fraction of vertices removed (0.0 = none, 0.9 = 90% reduction)"
    )
    tolerance: float = Field(..., description="Tolerance value applied")
    preserve_topology: bool = Field(
        ..., description="Whether topological preservation was enforced"
    )
    engine_used: str = Field(..., description="The GIS engine that computed the result")


class GISBoundingBoxRequest(BaseModel):
    """Input parameters for GIS bounding box computation."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    geometry: dict[str, Any] | list[Any] | str = Field(
        ...,
        description="Geometry as GeoJSON dict, Feature dict, coordinate list, bbox, or WKT string",
    )
    engine: str = Field(
        default="auto", description="Processing engine: 'auto', 'shapely', or 'fme'"
    )
    crs: str | None = Field(
        default=None, description="Optional CRS identifier (e.g. 'EPSG:4326', 'EPSG:2154')"
    )


class GISBoundingBoxResult(BaseModel):
    """Output payload for GIS bounding box computation."""

    minx: float = Field(..., description="Minimum X coordinate (west)")
    miny: float = Field(..., description="Minimum Y coordinate (south)")
    maxx: float = Field(..., description="Maximum X coordinate (east)")
    maxy: float = Field(..., description="Maximum Y coordinate (north)")
    bbox: list[float] = Field(..., description="Bounding box array [minx, miny, maxx, maxy]")
    geometry: dict[str, Any] = Field(
        ..., description="Bounding box represented as a 5-point GeoJSON Polygon"
    )
    width: float = Field(..., description="Width (maxx - minx) in CRS units")
    height: float = Field(..., description="Height (maxy - miny) in CRS units")
    area: float = Field(..., description="Bounding box area (width * height) in CRS units")
    geodesic_area_m2: float | None = Field(
        None, description="Approximate WGS84 geodesic bbox area in square metres (if geographic)"
    )
    crs: str | None = Field(None, description="CRS used or inferred")
    units: str = Field(default="planar_crs_units", description="Units of width/height/area")
    center: list[float] = Field(..., description="Center coordinate [center_x, center_y]")
    engine_used: str = Field(..., description="The GIS engine that computed the result")


# Schema aliases
GISIntersectionInput = GISIntersectionRequest
GISDifferenceInput = GISDifferenceRequest
GISSimplifyInput = GISSimplifyRequest
GISBoundingBoxInput = GISBoundingBoxRequest


# ------------------------------------------------------------------------------
# Coordinate, Buffer & Validation Tools
# ------------------------------------------------------------------------------


def gis_reproject(
    x: float,
    y: float,
    source_epsg: int = 4326,
    target_epsg: int = 2154,
) -> dict[str, Any]:
    """Reproject 2D coordinates between coordinate reference systems.

    Uses pyproj.Transformer when installed (supporting arbitrary EPSG pairs including
    reverse transforms and UTM zones), with built-in closed-form fallbacks for
    EPSG:4326 -> EPSG:3857 and EPSG:4326 -> EPSG:2154.
    """
    if not (math.isfinite(x) and math.isfinite(y)):
        return MCPToolResponse(
            success=False,
            error={
                "code": "VALIDATION_ERROR",
                "message": "Coordinates x and y must be finite floats",
            },
        ).to_dict()

    if source_epsg == target_epsg:
        return MCPToolResponse(
            success=True,
            data={
                "source_epsg": source_epsg,
                "target_epsg": target_epsg,
                "x": x,
                "y": y,
                "epsg": target_epsg,
            },
        ).to_dict()

    warnings: list[str] = []
    eff_y = y

    if source_epsg == 4326:
        if not (-180.0 <= x <= 180.0 and -90.0 <= y <= 90.0):
            return MCPToolResponse(
                success=False,
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "WGS84 coordinates must satisfy -180 <= x <= 180 and -90 <= y <= 90",
                },
            ).to_dict()
        if target_epsg == 3857 and abs(y) > WEB_MERCATOR_MAX_LAT:
            eff_y = max(min(y, WEB_MERCATOR_MAX_LAT), -WEB_MERCATOR_MAX_LAT)
            warnings.append(
                f"Latitude {y} clamped to Web Mercator domain [-{WEB_MERCATOR_MAX_LAT}, {WEB_MERCATOR_MAX_LAT}]."
            )

    # Prefer pyproj when available for full CRS support
    try:
        from pyproj import Transformer  # type: ignore[import-not-found]

        transformer = Transformer.from_crs(
            f"EPSG:{source_epsg}", f"EPSG:{target_epsg}", always_xy=True
        )
        out_x, out_y = transformer.transform(x, eff_y)
        if not (math.isfinite(out_x) and math.isfinite(out_y)):
            return MCPToolResponse(
                success=False,
                error={
                    "code": "REPROJECTION_ERROR",
                    "message": "Reprojected coordinates are non-finite",
                },
            ).to_dict()
        precision = 6 if target_epsg == 4326 else 3
        return MCPToolResponse(
            success=True,
            warnings=warnings,
            data={
                "source_epsg": source_epsg,
                "target_epsg": target_epsg,
                "x": round(float(out_x), precision),
                "y": round(float(out_y), precision),
                "engine_used": "pyproj",
            },
        ).to_dict()
    except ImportError:
        pass
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={"code": "REPROJECTION_ERROR", "message": f"pyproj reprojection failed: {err}"},
        ).to_dict()

    # Closed-form fallback for EPSG:4326 -> EPSG:3857 (Spherical Web Mercator)
    if source_epsg == 4326 and target_epsg == 3857:
        r_major = 6378137.0
        out_x = r_major * math.radians(x)
        lat_rad = math.radians(eff_y)
        out_y = r_major * math.log(math.tan(math.pi / 4.0 + lat_rad / 2.0))
        return MCPToolResponse(
            success=True,
            warnings=warnings,
            data={
                "source_epsg": source_epsg,
                "target_epsg": target_epsg,
                "x": round(out_x, 3),
                "y": round(out_y, 3),
                "engine_used": "builtin_closed_form",
            },
        ).to_dict()

    # Closed-form fallback for EPSG:4326 -> EPSG:2154 (Lambert-93 / RGF93 France)
    if source_epsg == 4326 and target_epsg == 2154:
        clamped_lat = max(min(eff_y, 89.999), -89.999)
        if clamped_lat != eff_y:
            warnings.append(
                "Near-polar latitude clamped to [-89.999, 89.999] for Lambert-93 formula."
            )
        deg_to_rad = math.pi / 180.0
        lon_rad = x * deg_to_rad
        lat_rad = clamped_lat * deg_to_rad
        a = 6378137.0
        e = 0.08181919106
        lc = 3.0 * deg_to_rad
        phi0 = 46.5 * deg_to_rad
        phi1 = 44.0 * deg_to_rad
        phi2 = 49.0 * deg_to_rad
        x0 = 700000.0
        y0 = 6600000.0

        m1 = math.cos(phi1) / math.sqrt(1.0 - e * e * math.sin(phi1) ** 2)
        m2 = math.cos(phi2) / math.sqrt(1.0 - e * e * math.sin(phi2) ** 2)
        t1 = math.tan(math.pi / 4.0 - phi1 / 2.0) / (
            ((1.0 - e * math.sin(phi1)) / (1.0 + e * math.sin(phi1))) ** (e / 2.0)
        )
        t2 = math.tan(math.pi / 4.0 - phi2 / 2.0) / (
            ((1.0 - e * math.sin(phi2)) / (1.0 + e * math.sin(phi2))) ** (e / 2.0)
        )
        t0 = math.tan(math.pi / 4.0 - phi0 / 2.0) / (
            ((1.0 - e * math.sin(phi0)) / (1.0 + e * math.sin(phi0))) ** (e / 2.0)
        )
        t = math.tan(math.pi / 4.0 - lat_rad / 2.0) / (
            ((1.0 - e * math.sin(lat_rad)) / (1.0 + e * math.sin(lat_rad))) ** (e / 2.0)
        )

        n = math.log(m1 / m2) / math.log(t1 / t2)
        f = m1 / (n * (t1**n))
        rho0 = a * f * (t0**n)
        rho = a * f * (t**n)
        gamma = n * (lon_rad - lc)

        l93_x = x0 + rho * math.sin(gamma)
        l93_y = y0 + rho0 - rho * math.cos(gamma)

        return MCPToolResponse(
            success=True,
            warnings=warnings,
            data={
                "source_epsg": source_epsg,
                "target_epsg": target_epsg,
                "x": round(l93_x, 2),
                "y": round(l93_y, 2),
                "engine_used": "builtin_closed_form",
            },
        ).to_dict()

    return MCPToolResponse(
        success=False,
        error={
            "code": "UNSUPPORTED_CRS",
            "message": f"Transformation EPSG:{source_epsg} -> EPSG:{target_epsg} requires pyproj or FME Form.",
        },
    ).to_dict()


def gis_buffer(
    center_lon: float,
    center_lat: float,
    radius_metres: float,
    num_points: int = 32,
) -> dict[str, Any]:
    """Generate a geographic circular buffer polygon as a standard GeoJSON geometry."""
    if not (
        math.isfinite(center_lon) and math.isfinite(center_lat) and math.isfinite(radius_metres)
    ):
        return MCPToolResponse(
            success=False,
            error={"code": "VALIDATION_ERROR", "message": "Coordinates and radius must be finite"},
        ).to_dict()

    if not (-180.0 <= center_lon <= 180.0 and -90.0 <= center_lat <= 90.0):
        return MCPToolResponse(
            success=False,
            error={
                "code": "VALIDATION_ERROR",
                "message": "Center coordinates must be valid WGS84 (-180..180 lon, -90..90 lat)",
            },
        ).to_dict()

    if radius_metres < 0.0:
        return MCPToolResponse(
            success=False,
            error={"code": "VALIDATION_ERROR", "message": "radius_metres must be >= 0"},
        ).to_dict()

    if not (3 <= num_points <= 1024):
        return MCPToolResponse(
            success=False,
            error={"code": "VALIDATION_ERROR", "message": "num_points must be between 3 and 1024"},
        ).to_dict()

    warnings: list[str] = []
    if abs(center_lat) >= 89.999:
        warnings.append(
            "Near-polar latitude detected; longitude span clamped to avoid polar singularity."
        )
    if radius_metres > 100_000.0:
        warnings.append("Large buffer radius (>100 km) uses spherical tangent-plane approximation.")

    coordinates: list[list[float]] = []
    earth_radius = 6378137.0
    lat_rad = math.radians(center_lat)
    lon_rad = math.radians(center_lon)
    safe_cos_lat = max(math.cos(math.radians(min(abs(center_lat), 89.999))), 1e-5)

    for i in range(num_points + 1):
        angle = (2.0 * math.pi * i) / num_points
        dx = radius_metres * math.cos(angle)
        dy = radius_metres * math.sin(angle)

        d_lat = dy / earth_radius
        d_lon = dx / (earth_radius * safe_cos_lat)

        pt_lat = max(-90.0, min(90.0, math.degrees(lat_rad + d_lat)))
        raw_lon = math.degrees(lon_rad + d_lon)
        pt_lon = ((raw_lon + 180.0) % 360.0) - 180.0
        coordinates.append([round(pt_lon, 6), round(pt_lat, 6)])

    if coordinates:
        coordinates[-1] = list(coordinates[0])

    geojson_polygon = {
        "type": "Polygon",
        "coordinates": [coordinates],
    }

    return MCPToolResponse(
        success=True,
        warnings=warnings,
        data={
            "center": [center_lon, center_lat],
            "radius_metres": radius_metres,
            "geometry": geojson_polygon,
        },
    ).to_dict()


def _validate_geojson_structure(obj: Any, issues: list[str], _depth: int = 0) -> None:
    """Recursively validate GeoJSON structural rules across all geometry types."""
    if _depth > MAX_RECURSION_DEPTH:
        issues.append(f"Geometry nesting exceeds maximum depth ({MAX_RECURSION_DEPTH})")
        return

    if not isinstance(obj, dict):
        issues.append("Geometry must be a GeoJSON object")
        return

    g_type = obj.get("type")
    if g_type == "Feature":
        inner = obj.get("geometry")
        if inner is None:
            issues.append("Feature geometry is null")
        else:
            _validate_geojson_structure(inner, issues, _depth + 1)
        return

    if g_type == "GeometryCollection":
        geoms = obj.get("geometries")
        if not isinstance(geoms, list):
            issues.append("GeometryCollection must have a 'geometries' list")
        elif not geoms:
            issues.append("GeometryCollection 'geometries' list is empty")
        else:
            for idx, sub in enumerate(geoms):
                sub_issues: list[str] = []
                _validate_geojson_structure(sub, sub_issues, _depth + 1)
                issues.extend(f"geometries[{idx}]: {msg}" for msg in sub_issues)
        return

    coords = obj.get("coordinates")
    if not g_type or coords is None:
        issues.append("Missing type or coordinates")
        return

    def _is_valid_pos(pos: Any) -> bool:
        return (
            isinstance(pos, (list, tuple))
            and len(pos) >= 2
            and all(
                isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(float(c))
                for c in pos[:3]
            )
        )

    def _check_ring(ring: Any, label: str) -> None:
        if not isinstance(ring, list) or len(ring) < 4:
            issues.append(f"{label} must contain at least 4 coordinate positions")
            return
        if not all(_is_valid_pos(pt) for pt in ring):
            issues.append(f"{label} contains invalid or non-finite coordinates")
            return
        if ring[0] != ring[-1]:
            issues.append(f"{label} is not closed (first vertex does not match last vertex)")

    if g_type == "Point":
        if not _is_valid_pos(coords):
            issues.append("Point coordinates must be a non-empty finite [x, y] position")
    elif g_type == "MultiPoint":
        if not isinstance(coords, list) or not coords or not all(_is_valid_pos(p) for p in coords):
            issues.append("MultiPoint coordinates must be a non-empty list of positions")
    elif g_type == "LineString":
        if (
            not isinstance(coords, list)
            or len(coords) < 2
            or not all(_is_valid_pos(p) for p in coords)
        ):
            issues.append("LineString must contain at least 2 finite positions")
    elif g_type == "MultiLineString":
        if not isinstance(coords, list) or not coords:
            issues.append("MultiLineString must contain at least one LineString")
        else:
            for idx, line in enumerate(coords):
                if (
                    not isinstance(line, list)
                    or len(line) < 2
                    or not all(_is_valid_pos(p) for p in line)
                ):
                    issues.append(
                        f"MultiLineString[{idx}] must contain at least 2 finite positions"
                    )
    elif g_type == "Polygon":
        if not isinstance(coords, list) or len(coords) == 0:
            issues.append("Polygon must contain at least one outer ring")
        else:
            _check_ring(coords[0], "Polygon outer ring")
            for idx, inner_ring in enumerate(coords[1:], start=1):
                _check_ring(inner_ring, f"Polygon inner ring [{idx}]")
    elif g_type == "MultiPolygon":
        if not isinstance(coords, list) or not coords:
            issues.append("MultiPolygon must contain at least one Polygon")
        else:
            for p_idx, poly in enumerate(coords):
                if not isinstance(poly, list) or not poly:
                    issues.append(f"MultiPolygon[{p_idx}] must contain at least one ring")
                else:
                    _check_ring(poly[0], f"MultiPolygon[{p_idx}] outer ring")
                    for r_idx, inner_ring in enumerate(poly[1:], start=1):
                        _check_ring(inner_ring, f"MultiPolygon[{p_idx}] inner ring [{r_idx}]")
    else:
        issues.append(f"Unsupported GeoJSON geometry type: {g_type}")


def gis_validate_geometry(geojson_geometry: dict[str, Any]) -> dict[str, Any]:
    """Validate a GeoJSON geometry for structural completeness, ring closure, and GEOS topology."""
    if not isinstance(geojson_geometry, dict):
        return MCPToolResponse(
            success=False,
            error={"code": "INVALID_GEOJSON", "message": "Input must be a GeoJSON dictionary"},
        ).to_dict()

    g_type = geojson_geometry.get("type")
    if not g_type or (
        g_type not in ("Feature", "GeometryCollection")
        and geojson_geometry.get("coordinates") is None
    ):
        return MCPToolResponse(
            success=False,
            error={"code": "INVALID_GEOJSON", "message": "Missing type or coordinates"},
        ).to_dict()

    issues: list[str] = []
    _validate_geojson_structure(geojson_geometry, issues)

    if HAS_SHAPELY and not issues:
        try:
            target = geojson_geometry.get("geometry") if g_type == "Feature" else geojson_geometry
            shp = shape(target)
            if shp.is_empty:
                issues.append("Geometry is empty")
            elif not shp.is_valid:
                reason = shapely.validation.explain_validity(shp)
                issues.append(f"Topological invalidity: {reason}")
        except Exception as err:
            issues.append(f"Shapely geometry validation failed: {err}")

    is_valid = len(issues) == 0
    return MCPToolResponse(
        success=True,
        data={"type": g_type, "valid": is_valid, "issues": issues},
    ).to_dict()


# ------------------------------------------------------------------------------
# High-Value GIS Overlay & Simplification Tools
# ------------------------------------------------------------------------------


def _resolve_shapely_engine_label(requested_engine: str) -> str:
    """Report the honest execution engine label when Shapely runs the operation."""
    if requested_engine == "fme":
        _get_fmeobjects()
        return "fme (shapely fallback)"
    return "shapely"


def gis_intersection(
    geom1: dict[str, Any] | str | GISIntersectionRequest | None = None,
    geom2: dict[str, Any] | str | None = None,
    engine: str = "auto",
    crs: str | None = None,
) -> dict[str, Any]:
    """Compute the topological intersection between two geospatial geometries."""
    if isinstance(geom1, GISIntersectionRequest):
        req = geom1
    elif geom1 is not None and geom2 is not None:
        try:
            req = GISIntersectionRequest(geom1=geom1, geom2=geom2, engine=engine, crs=crs)
        except Exception as err:
            return MCPToolResponse(
                success=False,
                error={"code": "VALIDATION_ERROR", "message": str(err)},
            ).to_dict()
    else:
        return MCPToolResponse(
            success=False,
            error={"code": "MISSING_ARGUMENTS", "message": "Both geom1 and geom2 are required"},
        ).to_dict()

    try:
        s1 = _parse_geometry(req.geom1)
        s2 = _parse_geometry(req.geom2)
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={"code": "INVALID_GEOMETRY", "message": str(err)},
        ).to_dict()

    if not HAS_SHAPELY:
        return MCPToolResponse(
            success=False,
            error={
                "code": "MISSING_DEPENDENCY",
                "message": "Shapely is required to compute geometric intersection",
            },
        ).to_dict()

    engine_used = _resolve_shapely_engine_label(req.engine)

    try:
        res = s1.intersection(s2)
        intersects = not res.is_empty
        is_empty = res.is_empty

        area = round(float(res.area), 6) if hasattr(res, "area") and not is_empty else 0.0
        length = round(float(res.length), 6) if hasattr(res, "length") and not is_empty else 0.0
        geom_type = res.geom_type if not is_empty else None
        geom_dict = _clean_geojson(mapping(res)) if not is_empty else None

        resolved_crs, units, geo_area, geo_len, warnings = _evaluate_crs_and_geodesic(
            res if not is_empty else None, req.crs
        )

        result_model = GISIntersectionResult(
            intersects=intersects,
            is_empty=is_empty,
            geometry=geom_dict,
            geometry_type=geom_type,
            area=area,
            length=length,
            geodesic_area_m2=geo_area,
            geodesic_length_m=geo_len,
            crs=resolved_crs,
            units=units,
            engine_used=engine_used,
        )
        return MCPToolResponse(
            success=True, warnings=warnings, data=result_model.model_dump()
        ).to_dict()
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={"code": "GEOMETRY_ERROR", "message": f"Intersection calculation failed: {err}"},
        ).to_dict()


def gis_difference(
    geom1: dict[str, Any] | str | GISDifferenceRequest | None = None,
    geom2: dict[str, Any] | str | None = None,
    engine: str = "auto",
    crs: str | None = None,
) -> dict[str, Any]:
    """Compute the topological difference between two geometries (geom1 minus geom2)."""
    if isinstance(geom1, GISDifferenceRequest):
        req = geom1
    elif geom1 is not None and geom2 is not None:
        try:
            req = GISDifferenceRequest(geom1=geom1, geom2=geom2, engine=engine, crs=crs)
        except Exception as err:
            return MCPToolResponse(
                success=False,
                error={"code": "VALIDATION_ERROR", "message": str(err)},
            ).to_dict()
    else:
        return MCPToolResponse(
            success=False,
            error={"code": "MISSING_ARGUMENTS", "message": "Both geom1 and geom2 are required"},
        ).to_dict()

    try:
        s1 = _parse_geometry(req.geom1)
        s2 = _parse_geometry(req.geom2)
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={"code": "INVALID_GEOMETRY", "message": str(err)},
        ).to_dict()

    if not HAS_SHAPELY:
        return MCPToolResponse(
            success=False,
            error={
                "code": "MISSING_DEPENDENCY",
                "message": "Shapely is required to compute geometric difference",
            },
        ).to_dict()

    engine_used = _resolve_shapely_engine_label(req.engine)

    try:
        res = s1.difference(s2)
        is_empty = res.is_empty

        area = round(float(res.area), 6) if hasattr(res, "area") and not is_empty else 0.0
        length = round(float(res.length), 6) if hasattr(res, "length") and not is_empty else 0.0
        geom_type = res.geom_type if not is_empty else None
        geom_dict = _clean_geojson(mapping(res)) if not is_empty else None

        resolved_crs, units, geo_area, geo_len, warnings = _evaluate_crs_and_geodesic(
            res if not is_empty else None, req.crs
        )

        result_model = GISDifferenceResult(
            is_empty=is_empty,
            geometry=geom_dict,
            geometry_type=geom_type,
            area=area,
            length=length,
            geodesic_area_m2=geo_area,
            geodesic_length_m=geo_len,
            crs=resolved_crs,
            units=units,
            engine_used=engine_used,
        )
        return MCPToolResponse(
            success=True, warnings=warnings, data=result_model.model_dump()
        ).to_dict()
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={"code": "GEOMETRY_ERROR", "message": f"Difference calculation failed: {err}"},
        ).to_dict()


def gis_simplify(
    geometry: dict[str, Any] | str | GISSimplifyRequest | None = None,
    tolerance: float = 0.01,
    preserve_topology: bool = True,
    engine: str = "auto",
) -> dict[str, Any]:
    """Simplify a geometry using Douglas-Peucker with optional topology preservation."""
    if isinstance(geometry, GISSimplifyRequest):
        req = geometry
    elif geometry is not None:
        try:
            req = GISSimplifyRequest(
                geometry=geometry,
                tolerance=tolerance,
                preserve_topology=preserve_topology,
                engine=engine,
            )
        except Exception as err:
            return MCPToolResponse(
                success=False,
                error={"code": "VALIDATION_ERROR", "message": str(err)},
            ).to_dict()
    else:
        return MCPToolResponse(
            success=False,
            error={"code": "MISSING_ARGUMENTS", "message": "geometry is required"},
        ).to_dict()

    try:
        parsed_geom = _parse_geometry(req.geometry)
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={"code": "INVALID_GEOMETRY", "message": str(err)},
        ).to_dict()

    if HAS_SHAPELY and hasattr(parsed_geom, "simplify"):
        engine_used = _resolve_shapely_engine_label(req.engine)
        try:
            orig_vertices = _count_vertices(parsed_geom)
            res = parsed_geom.simplify(
                tolerance=req.tolerance,
                preserve_topology=req.preserve_topology,
            )
            is_empty = bool(getattr(res, "is_empty", False))
            simp_vertices = 0 if is_empty else _count_vertices(res)
            reduction = (
                round((orig_vertices - simp_vertices) / orig_vertices, 4)
                if orig_vertices > 0
                else 0.0
            )

            result_model = GISSimplifyResult(
                geometry=None if is_empty else _clean_geojson(mapping(res)),
                geometry_type=None if is_empty else res.geom_type,
                original_vertices=orig_vertices,
                simplified_vertices=simp_vertices,
                reduction_ratio=reduction,
                tolerance=req.tolerance,
                preserve_topology=req.preserve_topology,
                engine_used=engine_used,
            )
            return MCPToolResponse(success=True, data=result_model.model_dump()).to_dict()
        except Exception as err:
            return MCPToolResponse(
                success=False,
                error={"code": "SIMPLIFY_ERROR", "message": f"Simplification failed: {err}"},
            ).to_dict()

    return MCPToolResponse(
        success=False,
        error={
            "code": "MISSING_DEPENDENCY",
            "message": "Shapely is required for geometric simplification",
        },
    ).to_dict()


def gis_bounding_box(
    geometry: dict[str, Any] | list[Any] | str | GISBoundingBoxRequest | None = None,
    engine: str = "auto",
    crs: str | None = None,
) -> dict[str, Any]:
    """Calculate the minimum bounding box (envelope) of any geospatial geometry or coordinates."""
    if isinstance(geometry, GISBoundingBoxRequest):
        req = geometry
    elif geometry is not None:
        try:
            req = GISBoundingBoxRequest(geometry=geometry, engine=engine, crs=crs)
        except Exception as err:
            return MCPToolResponse(
                success=False,
                error={"code": "VALIDATION_ERROR", "message": str(err)},
            ).to_dict()
    else:
        return MCPToolResponse(
            success=False,
            error={"code": "MISSING_ARGUMENTS", "message": "geometry is required"},
        ).to_dict()

    engine_used = "shapely"
    minx: float | None = None
    miny: float | None = None
    maxx: float | None = None
    maxy: float | None = None

    # Native FME Form fmeobjects implementation
    if req.engine == "fme":
        fme = _get_fmeobjects()
        if fme is not None:
            try:
                feat = fme.FMEFeature()
                wkt_text = None
                if isinstance(req.geometry, str) and not req.geometry.strip().startswith("{"):
                    wkt_text = req.geometry.strip()
                elif HAS_SHAPELY:
                    parsed = _parse_geometry(req.geometry)
                    if hasattr(parsed, "wkt") and not getattr(parsed, "is_empty", False):
                        wkt_text = parsed.wkt

                if wkt_text:
                    feat.importGeometryFromOGCWKT(wkt_text)
                    ((fx1, fy1), (fx2, fy2)) = feat.boundingBox()
                    vals = (float(fx1), float(fy1), float(fx2), float(fy2))
                    if all(math.isfinite(v) for v in vals):
                        minx, miny, maxx, maxy = vals
                        engine_used = "fme (fmeobjects)"
            except Exception:
                pass

    # Shapely or pure-Python coordinate extraction
    if minx is None or miny is None or maxx is None or maxy is None:
        try:
            parsed_geom = (
                _parse_geometry(req.geometry)
                if not isinstance(req.geometry, list)
                else req.geometry
            )
            minx, miny, maxx, maxy = _extract_bounding_box(parsed_geom)
            if req.engine == "fme":
                engine_used = (
                    "fme (shapely fallback)" if HAS_SHAPELY else "fme (pure_python fallback)"
                )
            else:
                engine_used = "shapely" if HAS_SHAPELY else "pure_python"
        except Exception as err:
            return MCPToolResponse(
                success=False,
                error={
                    "code": "INVALID_GEOMETRY",
                    "message": f"Bounding box extraction failed: {err}",
                },
            ).to_dict()

    width = round(maxx - minx, 6)
    height = round(maxy - miny, 6)
    area = round(width * height, 6)
    center = [round((minx + maxx) / 2.0, 6), round((miny + maxy) / 2.0, 6)]
    bbox_list = [round(minx, 6), round(miny, 6), round(maxx, 6), round(maxy, 6)]

    geojson_box = {
        "type": "Polygon",
        "coordinates": [
            [
                [round(minx, 6), round(miny, 6)],
                [round(maxx, 6), round(miny, 6)],
                [round(maxx, 6), round(maxy, 6)],
                [round(minx, 6), round(maxy, 6)],
                [round(minx, 6), round(miny, 6)],
            ]
        ],
    }

    warnings: list[str] = []
    geo_area: float | None = None
    resolved_crs = req.crs
    units = "planar_crs_units"
    is_wgs84 = (req.crs is not None and "4326" in req.crs.upper()) or (
        req.crs is None and _looks_like_wgs84_bounds(minx, miny, maxx, maxy)
    )
    if is_wgs84:
        resolved_crs = req.crs or "EPSG:4326 (inferred)"
        units = "degrees_planar"
        box_ring = [(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy), (minx, miny)]
        geo_area = round(_spherical_ring_area_m2(box_ring), 3)
        warnings.append(
            "Bounding box width/height/area are in CRS units (degrees if EPSG:4326); "
            "see geodesic_area_m2 for approximate metric area."
        )

    result_model = GISBoundingBoxResult(
        minx=round(minx, 6),
        miny=round(miny, 6),
        maxx=round(maxx, 6),
        maxy=round(maxy, 6),
        bbox=bbox_list,
        geometry=geojson_box,
        width=width,
        height=height,
        area=area,
        geodesic_area_m2=geo_area,
        crs=resolved_crs,
        units=units,
        center=center,
        engine_used=engine_used,
    )
    return MCPToolResponse(
        success=True, warnings=warnings, data=result_model.model_dump()
    ).to_dict()


__all__ = [
    # Schemas
    "GISIntersectionRequest",
    "GISIntersectionInput",
    "GISIntersectionResult",
    "GISDifferenceRequest",
    "GISDifferenceInput",
    "GISDifferenceResult",
    "GISSimplifyRequest",
    "GISSimplifyInput",
    "GISSimplifyResult",
    "GISBoundingBoxRequest",
    "GISBoundingBoxInput",
    "GISBoundingBoxResult",
    # Tools
    "gis_reproject",
    "gis_buffer",
    "gis_validate_geometry",
    "gis_intersection",
    "gis_difference",
    "gis_simplify",
    "gis_bounding_box",
]
