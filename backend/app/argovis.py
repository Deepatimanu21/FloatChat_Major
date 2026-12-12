import json
import os
from datetime import datetime, timezone
from typing import Any

import httpx

from .models import QueryFilters


ARGOVIS_BASE_URL = os.getenv("ARGOVIS_API_URL", "https://argovis-api.colorado.edu").rstrip("/")
_API_KEYS = {"TEMP": "temperature", "PSAL": "salinity", "PRES": "pressure"}


class ArgovisError(RuntimeError):
    pass


def validate_profiles(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ArgovisError("Argovis returned an unexpected response; expected a JSON array of profiles.")
    if any(not isinstance(profile, dict) for profile in payload):
        raise ArgovisError("Argovis returned an invalid profile entry.")
    return payload


async def fetch_profiles(filters: QueryFilters) -> tuple[list[dict[str, Any]], str]:
    params: list[tuple[str, str]] = []
    if filters.float_id:
        params.append(("platform", filters.float_id))
    if filters.date_range:
        params.extend(
            [
                ("startDate", f"{filters.date_range.start.isoformat()}T00:00:00.000Z"),
                ("endDate", f"{filters.date_range.end.isoformat()}T23:59:59.999Z"),
            ]
        )
    if filters.region:
        region = filters.region
        if region.latitude_min is not None:
            params.append(
                (
                    "box",
                    json.dumps(
                        [
                            [region.longitude_min, region.latitude_min],
                            [region.longitude_max, region.latitude_max],
                        ],
                        separators=(",", ":"),
                    ),
                )
            )
        elif region.center_latitude is not None and region.radius_km is not None:
            params.extend(
                [
                    ("center", f"{region.center_longitude},{region.center_latitude}"),
                    ("radius", str(region.radius_km)),
                ]
            )

    requested = set(filters.parameters)
    if filters.pressure_range:
        requested.add("PRES")
    data_keys = [_API_KEYS[parameter] for parameter in ("TEMP", "PSAL", "PRES") if parameter in requested]
    if data_keys:
        params.append(("data", ",".join(data_keys)))
    if filters.pressure_range:
        params.append(("verticalRange", f"{filters.pressure_range.min},{filters.pressure_range.max}"))

    retrieved_at = datetime.now(timezone.utc).isoformat()
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            response = await client.get(f"{ARGOVIS_BASE_URL}/argo", params=params)
    except httpx.RequestError as exc:
        raise ArgovisError(f"Could not connect to Argovis: {exc}") from exc

    if response.status_code == 404:
        try:
            if response.json() == []:
                return [], retrieved_at
        except ValueError:
            pass
    if response.is_error:
        detail = response.text[:1000]
        raise ArgovisError(f"Argovis returned HTTP {response.status_code}: {detail}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise ArgovisError("Argovis returned a response that was not valid JSON.") from exc
    return validate_profiles(payload), retrieved_at
