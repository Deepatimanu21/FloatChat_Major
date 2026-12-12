from datetime import date

import pytest

from app.argovis import ArgovisError, validate_profiles
from app.models import DateRange, PressureRange, QueryFilters, Region
from app.processing import process_profiles
from app.query_parser import understand_prompt


def test_understands_parameters_dates_and_pressure_dbar():
    filters = understand_prompt(
        "Retrieve temperature and salinity between January and March 2025 at pressure between 0 and 1000 dbar"
    )
    assert filters.parameters == ["TEMP", "PSAL"]
    assert filters.date_range == DateRange(start=date(2025, 1, 1), end=date(2025, 3, 31))
    assert filters.pressure_range == PressureRange(min=0, max=1000)


def test_named_ocean_requests_bounds_instead_of_guessing():
    filters = understand_prompt("Show temperature observations in the Indian Ocean")
    assert filters.region == Region(name="indian ocean")
    assert "explicit latitude and longitude bounds" in filters.clarification


def test_depth_metres_is_not_treated_as_pressure():
    filters = understand_prompt("Show observations at depths between 0 and 1000 metres")
    assert filters.pressure_range is None
    assert "will not treat metres as dbar" in filters.clarification


def test_process_profiles_applies_date_pressure_and_box_filters():
    profiles = [
        {
            "_id": "1234567_1",
            "timestamp": "2025-01-15T00:00:00.000Z",
            "geolocation": {"type": "Point", "coordinates": [75, 10]},
            "cycle_number": 1,
            "data": [[10.0, 11.0, 12.0], [0.0, 100.0, 1200.0]],
            "data_info": [
                ["temperature", "pressure"],
                ["units", "data_keys_mode"],
                [["degree_Celsius", "D"], ["decibar", "D"]],
            ],
        },
        {
            "_id": "1234568_1",
            "timestamp": "2024-12-15T00:00:00.000Z",
            "geolocation": {"type": "Point", "coordinates": [75, 10]},
            "data": [[20.0], [50.0]],
            "data_info": [
                ["temperature", "pressure"],
                ["units", "data_keys_mode"],
                [["degree_Celsius", "D"], ["decibar", "D"]],
            ],
        },
    ]
    filters = QueryFilters(
        parameters=["TEMP"],
        date_range=DateRange(start=date(2025, 1, 1), end=date(2025, 1, 31)),
        pressure_range=PressureRange(min=0, max=1000),
        region=Region(latitude_min=9, latitude_max=11, longitude_min=74, longitude_max=76),
    )

    rows, profile_count, observation_count = process_profiles(profiles, filters)

    assert profile_count == 1
    assert observation_count == 2
    assert len(rows) == 2
    assert [row["temp"] for row in rows] == [10.0, 11.0]
    assert all(row["units"]["PRES"] == "decibar" for row in rows)


def test_argovis_response_validation_rejects_unexpected_payloads():
    assert validate_profiles([{"_id": "1234567_1"}]) == [{"_id": "1234567_1"}]
    with pytest.raises(ArgovisError, match="expected a JSON array"):
        validate_profiles({"profiles": []})
    with pytest.raises(ArgovisError, match="invalid profile entry"):
        validate_profiles([None])


def test_point_search_requires_and_understands_radius():
    filters = understand_prompt("Find temperature near 10°N, 75°E within 40 km")
    assert filters.region == Region(center_latitude=10, center_longitude=75, radius_km=40)
    assert filters.clarification is None


def test_invalid_coordinates_and_dates_are_reported_for_clarification():
    bad_coordinates = understand_prompt("Find profiles in latitude 95 to 100 and longitude 10 to 20")
    bad_date = understand_prompt("Show profiles on 2025-02-31")
    assert "outside valid" in bad_coordinates.clarification
    assert bad_date.date_range is None
    assert "date is invalid" in bad_date.clarification
