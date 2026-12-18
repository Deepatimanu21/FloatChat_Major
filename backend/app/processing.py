import math
import re
from typing import Any

import pandas as pd
from shapely import intersects_xy
from shapely.geometry.base import BaseGeometry

from .models import QueryFilters


_DATA_KEYS = {"TEMP": "temperature", "PSAL": "salinity", "PRES": "pressure"}


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _profile_rows(profile: dict[str, Any]) -> list[dict[str, Any]]:
    info = profile.get("data_info")
    data = profile.get("data")
    if not isinstance(info, list) or not info or not isinstance(info[0], list) or not isinstance(data, list):
        return []

    keys = info[0]
    units_and_modes = info[2] if len(info) > 2 and isinstance(info[2], list) else []
    measurement_arrays: dict[str, list[Any]] = {}
    units: dict[str, str] = {}
    for index, key in enumerate(keys):
        if index >= len(data) or not isinstance(data[index], list):
            continue
        code = next((code for code, api_key in _DATA_KEYS.items() if api_key == key), None)
        if not code:
            continue
        measurement_arrays[code] = data[index]
        metadata = units_and_modes[index] if index < len(units_and_modes) else None
        if isinstance(metadata, list) and metadata and isinstance(metadata[0], str):
            units[code] = metadata[0]

    if not measurement_arrays:
        return []
    count = max(map(len, measurement_arrays.values()))
    geo = profile.get("geolocation")
    coordinates = geo.get("coordinates") if isinstance(geo, dict) else None
    longitude = _finite_number(coordinates[0]) if isinstance(coordinates, list) and len(coordinates) >= 2 else None
    latitude = _finite_number(coordinates[1]) if isinstance(coordinates, list) and len(coordinates) >= 2 else None
    profile_id = profile.get("_id")
    float_id = None
    if isinstance(profile_id, str):
        match = re.match(r"^(\d+)_", profile_id)
        float_id = match.group(1) if match else None
    timestamp = profile.get("timestamp")

    rows = []
    for index in range(count):
        row: dict[str, Any] = {
            "profile_id": profile_id,
            "float_id": float_id,
            "timestamp": timestamp,
            "latitude": latitude,
            "longitude": longitude,
            "cycle_number": profile.get("cycle_number"),
            "units": dict(units),
        }
        for code, values in measurement_arrays.items():
            row[code.lower()] = _finite_number(values[index]) if index < len(values) else None
        rows.append(row)
    return rows


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    value = math.sin(delta_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    return radius * 2 * math.atan2(math.sqrt(value), math.sqrt(1 - value))


def process_profiles(
    profiles: list[dict[str, Any]],
    filters: QueryFilters,
    spatial_geometry: BaseGeometry | None = None,
) -> tuple[list[dict[str, Any]], int, int]:
    rows = [row for profile in profiles for row in _profile_rows(profile)]
    if not rows:
        return [], 0, 0
    frame = pd.DataFrame(rows)

    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce", utc=True)
    frame["latitude"] = pd.to_numeric(frame["latitude"], errors="coerce")
    frame["longitude"] = pd.to_numeric(frame["longitude"], errors="coerce")
    for column in ("temp", "psal", "pres"):
        if column in frame:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")

    frame = frame.dropna(subset=["timestamp", "latitude", "longitude"])
    frame = frame[frame["latitude"].between(-90, 90) & frame["longitude"].between(-180, 180)]
    if filters.date_range:
        start = pd.Timestamp(filters.date_range.start, tz="UTC")
        end = pd.Timestamp(filters.date_range.end, tz="UTC") + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
        frame = frame[frame["timestamp"].between(start, end)]

    if filters.float_id:
        frame = frame[frame["float_id"].astype("string") == filters.float_id]

    region = filters.region
    if region:
        if region.latitude_min is not None:
            frame = frame[
                frame["latitude"].between(region.latitude_min, region.latitude_max)
                & frame["longitude"].between(region.longitude_min, region.longitude_max)
            ]
        elif region.center_latitude is not None and region.radius_km is not None:
            distances = frame.apply(
                lambda row: _distance_km(
                    region.center_latitude,
                    region.center_longitude,
                    row["latitude"],
                    row["longitude"],
                ),
                axis=1,
            )
            frame = frame[distances <= region.radius_km]

    if spatial_geometry is not None:
        inside_area = intersects_xy(
            spatial_geometry,
            frame["longitude"].to_numpy(),
            frame["latitude"].to_numpy(),
        )
        frame = frame[inside_area]

    if filters.pressure_range:
        if "pres" not in frame:
            return [], 0, 0
        frame = frame[
            frame["pres"].between(filters.pressure_range.min, filters.pressure_range.max, inclusive="both")
        ]

    data_columns = [parameter.lower() for parameter in filters.parameters if parameter.lower() in frame]
    if data_columns:
        frame = frame[frame[data_columns].notna().any(axis=1)]
    frame = frame.drop_duplicates(subset=[column for column in frame.columns if column != "units"])
    matching_profiles = int(frame["profile_id"].nunique())
    matching_observations = len(frame)
    frame = frame.sort_values(["timestamp", "profile_id"], kind="stable")
    frame = frame.head(filters.max_records)

    records = frame.where(pd.notna(frame), None).to_dict(orient="records")
    for row in records:
        if hasattr(row.get("timestamp"), "isoformat"):
            row["timestamp"] = row["timestamp"].isoformat().replace("+00:00", "Z")
        for key in ("latitude", "longitude", "temp", "psal", "pres"):
            value = row.get(key)
            if isinstance(value, float) and not math.isfinite(value):
                row[key] = None
    return records, matching_profiles, matching_observations
