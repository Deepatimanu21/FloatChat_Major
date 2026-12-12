import calendar
import re
from datetime import date

from pydantic import ValidationError

from .models import DateRange, PressureRange, QueryFilters, Region


_PARAMETERS = {
    "temp": "TEMP",
    "temperature": "TEMP",
    "psal": "PSAL",
    "salinity": "PSAL",
    "salinities": "PSAL",
    "pres": "PRES",
    "pressure": "PRES",
    "pressures": "PRES",
}
_MONTHS = {
    name.lower(): number
    for number, name in enumerate(calendar.month_name)
    if name
}
_MONTHS.update({name.lower(): number for number, name in enumerate(calendar.month_abbr) if name})
_NAMED_REGIONS = (
    "indian ocean",
    "pacific ocean",
    "atlantic ocean",
    "southern ocean",
    "arctic ocean",
    "arabian sea",
    "mediterranean sea",
    "red sea",
    "bay of bengal",
)


def _month_date_range(start_month: int, end_month: int, year: int) -> DateRange:
    return DateRange(
        start=date(year, start_month, 1),
        end=date(year, end_month, calendar.monthrange(year, end_month)[1]),
    )


def _parse_dates(prompt: str) -> DateRange | None:
    iso_dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", prompt)
    if len(iso_dates) >= 2:
        return DateRange(start=date.fromisoformat(iso_dates[0]), end=date.fromisoformat(iso_dates[1]))
    if len(iso_dates) == 1:
        value = date.fromisoformat(iso_dates[0])
        return DateRange(start=value, end=value)

    month_names = "|".join(sorted(_MONTHS, key=len, reverse=True))
    month_range = re.search(
        rf"\b(?:between|from)\s+({month_names})\s+(?:and|to|through)\s+"
        rf"({month_names})\s+(\d{{4}})\b",
        prompt,
        re.IGNORECASE,
    )
    if month_range:
        start_month, end_month, year = month_range.groups()
        return _month_date_range(_MONTHS[start_month.lower()], _MONTHS[end_month.lower()], int(year))

    one_month = re.search(rf"\b({month_names})\s+(\d{{4}})\b", prompt, re.IGNORECASE)
    if one_month:
        month, year = one_month.groups()
        return _month_date_range(_MONTHS[month.lower()], _MONTHS[month.lower()], int(year))

    year_only = re.search(r"\b(?:in|during|for)\s+(20\d{2})\b", prompt, re.IGNORECASE)
    if year_only:
        year = int(year_only.group(1))
        return DateRange(start=date(year, 1, 1), end=date(year, 12, 31))
    return None


def _signed_coordinate(value: str, hemisphere: str | None) -> float:
    coordinate = float(value)
    if hemisphere and hemisphere.upper() in {"S", "W"}:
        return -abs(coordinate)
    if hemisphere and hemisphere.upper() in {"N", "E"}:
        return abs(coordinate)
    return coordinate


def _parse_region(prompt: str) -> tuple[Region | None, str | None]:
    near_point = re.search(
        r"\b(?:near|around|within)\s+(-?\d+(?:\.\d+)?)\s*°?\s*([NS])?"
        r"\s*[, ]+\s*(-?\d+(?:\.\d+)?)\s*°?\s*([EW])?",
        prompt,
        re.IGNORECASE,
    )
    if near_point:
        lat = _signed_coordinate(near_point.group(1), near_point.group(2))
        lon = _signed_coordinate(near_point.group(3), near_point.group(4))
        radius = re.search(r"\b(?:within\s+)?(\d+(?:\.\d+)?)\s*(?:km|kilomet(?:er|re)s?)\b", prompt, re.IGNORECASE)
        if not radius:
            return Region(center_latitude=lat, center_longitude=lon), (
                "A radius in kilometres is needed for a point search (for example, within 50 km)."
            )
        return Region(
            center_latitude=lat,
            center_longitude=lon,
            radius_km=float(radius.group(1)),
        ), None

    bbox = re.search(
        r"\b(?:bbox|bounding box)\s*[:=]?\s*"
        r"\[?\s*(-?\d+(?:\.\d+)?)\s*[, ]+\s*(-?\d+(?:\.\d+)?)\s*[, ]+\s*"
        r"(-?\d+(?:\.\d+)?)\s*[, ]+\s*(-?\d+(?:\.\d+)?)\s*\]?",
        prompt,
        re.IGNORECASE,
    )
    if bbox:
        lat_min, lat_max, lon_min, lon_max = map(float, bbox.groups())
        return Region(
            latitude_min=lat_min,
            latitude_max=lat_max,
            longitude_min=lon_min,
            longitude_max=lon_max,
        ), None

    latitude = re.search(
        r"\b(?:lat|latitude)\s*(?:from|between|:|=)?\s*(-?\d+(?:\.\d+)?)"
        r"\s*(?:to|and|through)\s*(-?\d+(?:\.\d+)?)",
        prompt,
        re.IGNORECASE,
    )
    longitude = re.search(
        r"\b(?:lon|long|longitude)\s*(?:from|between|:|=)?\s*(-?\d+(?:\.\d+)?)"
        r"\s*(?:to|and|through)\s*(-?\d+(?:\.\d+)?)",
        prompt,
        re.IGNORECASE,
    )
    if latitude and longitude:
        lat_min, lat_max = map(float, latitude.groups())
        lon_min, lon_max = map(float, longitude.groups())
        return Region(
            latitude_min=lat_min,
            latitude_max=lat_max,
            longitude_min=lon_min,
            longitude_max=lon_max,
        ), None

    region_name = next((name for name in _NAMED_REGIONS if name in prompt.lower()), None)
    if region_name:
        return Region(name=region_name), (
            f"Argovis does not provide a named-ocean/sea filter. Supply explicit latitude and longitude "
            f"bounds for {region_name.title()} to search without assuming a geographic definition."
        )
    return None, None


def understand_prompt(prompt: str) -> QueryFilters:
    normalized = prompt.strip()
    lowered = normalized.lower()
    parameter_names = {
        code
        for token, code in _PARAMETERS.items()
        if re.search(rf"\b{re.escape(token)}\b", lowered)
    }

    try:
        region, clarification = _parse_region(lowered)
    except ValidationError:
        region = None
        clarification = "The supplied geographic coordinates are outside valid latitude or longitude bounds."
    if re.search(r"\bdepths?\b", lowered):
        clarification = (
            "The request specifies depth in metres. Argovis exposes a verticalRange filter and reports "
            "Argo pressure in dbar; FloatChat will not treat metres as dbar or convert them implicitly. "
            "Please provide a pressure range in dbar."
        )
        pressure_range = None
    elif re.search(r"\b(?:pressure|pres|dbar)\b", lowered):
        pressure = re.search(
            r"\b(?:pressure|pres)(?:\s+range)?\s*(?:from|between|of|:|=)?\s*"
            r"(-?\d+(?:\.\d+)?)\s*(?:to|and|through|-)\s*(-?\d+(?:\.\d+)?)"
            r"(?:\s*dbar)?\b",
            lowered,
            re.IGNORECASE,
        )
        if pressure:
            low, high = map(float, pressure.groups())
            if low < 0:
                pressure_range = None
                clarification = "Pressure must be non-negative and expressed in dbar."
            elif low <= high:
                pressure_range = PressureRange(min=low, max=high)
            else:
                pressure_range = None
                clarification = "The minimum pressure must not exceed the maximum pressure."
        else:
            pressure_range = None
    else:
        pressure_range = None
    if pressure_range and "pressure" in lowered and not re.search(
        r"\b(?:pressure|pres)\s+(?:observations?|data|values?)\b", lowered
    ):
        parameter_names.discard("PRES")
    parameters = [code for code in ("TEMP", "PSAL", "PRES") if code in parameter_names]

    float_match = re.search(
        r"\b(?:float|wmo|platform)(?:\s+id)?\s*(?:is|=|#|:)?\s*(\d{5,9})\b",
        lowered,
    )
    limit_match = re.search(r"\b(?:max(?:imum)?|limit(?:ed)?\s+to)\s+(\d+)\s+(?:observations?|records?|rows?)\b", lowered)
    max_records = int(limit_match.group(1)) if limit_match else 500
    if max_records > 5000:
        clarification = "The requested result limit exceeds FloatChat's maximum of 5,000 observations."
        max_records = 5000

    if region and all(
        value is None
        for value in (region.latitude_min, region.latitude_max, region.center_latitude)
    ) and not clarification:
        clarification = "Please specify explicit geographic bounds or a coordinate and search radius."
    if region and region.latitude_min is not None:
        if region.latitude_min > region.latitude_max or region.longitude_min > region.longitude_max:
            clarification = "Geographic minimum bounds must not exceed their corresponding maximum bounds."

    try:
        date_range = _parse_dates(lowered)
    except ValueError:
        date_range = None
        clarification = "The supplied date is invalid. Use a valid date such as 2025-01-31."
    if date_range and date_range.start > date_range.end:
        clarification = "The start date must not be after the end date."

    return QueryFilters(
        parameters=parameters or ["TEMP", "PSAL", "PRES"],
        region=region,
        date_range=date_range,
        pressure_range=pressure_range,
        float_id=float_match.group(1) if float_match else None,
        max_records=max_records,
        clarification=clarification,
    )
