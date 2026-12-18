from dataclasses import dataclass
import re
from typing import Any

import httpx
from shapely.errors import GEOSException
from shapely import unary_union
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry


MARINE_REGIONS_WFS = "https://geo.vliz.be/geoserver/MarineRegions/wfs"
OCEANS = (
    "Arctic Ocean",
    "Atlantic Ocean",
    "Indian Ocean",
    "Pacific Ocean",
    "Southern Ocean",
)
_REQUEST_TIMEOUT = 45.0
_ocean_cache: dict[str, BaseGeometry] = {}
_country_cache: dict[str, BaseGeometry] = {}


class GeographyError(RuntimeError):
    pass


@dataclass(frozen=True)
class SearchArea:
    geometry: BaseGeometry | None
    bounds: tuple[float, float, float, float] | None


async def _fetch_features(
    layer: str,
    cql_filter: str,
    *,
    count: int,
) -> list[dict[str, Any]]:
    params = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": f"MarineRegions:{layer}",
        "outputFormat": "application/json",
        "count": str(count),
        "CQL_FILTER": cql_filter,
    }
    try:
        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
            response = await client.get(MARINE_REGIONS_WFS, params=params)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise GeographyError(f"Could not retrieve geographic boundaries from Marine Regions: {exc}") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("features"), list):
        raise GeographyError("Marine Regions returned an invalid GeoJSON feature collection.")
    matched = payload.get("numberMatched")
    if matched not in (None, "unknown"):
        try:
            if int(matched) > count:
                raise GeographyError(
                    "The selected country has too many boundary features to process safely."
                )
        except (TypeError, ValueError) as exc:
            raise GeographyError("Marine Regions returned an invalid feature count.") from exc
    return payload["features"]


async def _ocean_geometry(ocean: str) -> BaseGeometry:
    if ocean not in OCEANS:
        raise GeographyError("Select one of the listed oceans.")
    if ocean in _ocean_cache:
        return _ocean_cache[ocean]

    escaped_ocean = ocean.replace("'", "''")
    features = await _fetch_features(
        "goas",
        f"name='{escaped_ocean}'",
        count=1,
    )
    if len(features) != 1 or not features[0].get("geometry"):
        raise GeographyError(f"Marine Regions has no boundary for {ocean}.")
    try:
        geometry = shape(features[0]["geometry"])
    except (TypeError, ValueError) as exc:
        raise GeographyError(f"Marine Regions returned an invalid {ocean} boundary.") from exc
    if geometry.is_empty or not geometry.is_valid:
        raise GeographyError(f"Marine Regions returned an unusable {ocean} boundary.")
    _ocean_cache[ocean] = geometry
    return geometry


async def _country_eez_geometry(country: str) -> BaseGeometry:
    normalized_country = country.strip()
    if not normalized_country:
        raise GeographyError("Enter a country name.")
    if not re.fullmatch(r"[\w .,'’()-]{1,100}", normalized_country, flags=re.UNICODE):
        raise GeographyError("Enter a valid country name.")
    cache_key = normalized_country.casefold()
    if cache_key in _country_cache:
        return _country_cache[cache_key]

    escaped_country = normalized_country.replace("'", "''")
    cql_filter = (
        f"territory1 ILIKE '{escaped_country}' "
        f"OR sovereign1 ILIKE '{escaped_country}'"
    )
    features = await _fetch_features("eez_iho", cql_filter, count=5000)
    geometries = []
    for feature in features:
        geometry_json = feature.get("geometry")
        if not geometry_json:
            continue
        try:
            geometry = shape(geometry_json)
        except (TypeError, ValueError) as exc:
            raise GeographyError("Marine Regions returned an invalid country EEZ boundary.") from exc
        if not geometry.is_empty and geometry.is_valid:
            geometries.append(geometry)
    if not geometries:
        raise GeographyError(
            f"No mapped EEZ boundary was found for “{normalized_country}”. Check the country name."
        )
    geometry = unary_union(geometries)
    _country_cache[cache_key] = geometry
    return geometry


async def search_area(ocean: str, country: str) -> SearchArea:
    ocean_geometry, country_geometry = await _ocean_geometry(ocean), await _country_eez_geometry(country)
    try:
        geometry = country_geometry.intersection(ocean_geometry)
    except GEOSException as exc:
        raise GeographyError(f"Could not intersect the selected ocean and country boundaries: {exc}") from exc
    if geometry.is_empty:
        return SearchArea(geometry=None, bounds=None)
    if not geometry.is_valid:
        raise GeographyError("The selected ocean and country boundaries could not be combined safely.")
    bounds = tuple(float(value) for value in geometry.bounds)
    return SearchArea(geometry=geometry, bounds=bounds)
