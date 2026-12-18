import asyncio
from datetime import date, datetime, timezone

import pytest
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from shapely.geometry import Polygon, box

from app.argovis import ArgovisError, validate_profiles
from app import db, geography
from app.geography import SearchArea
from app.main import app
from app.models import DateRange, PressureRange, QueryFilters, QueryResponse, Region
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


def test_sqlite_threads_store_ordered_messages(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOATCHAT_DB_PATH", str(tmp_path / "floatchat.db"))
    db.init_db()
    thread = db.create_thread("Indian Ocean search")
    db.add_message(thread["id"], "user", "Show temperature in the Indian Ocean")
    db.add_message(
        thread["id"],
        "assistant",
        "Retrieve observations.",
        {"prompt": "Show temperature", "records": []},
    )

    stored = db.get_thread(thread["id"])
    assert stored["title"] == "Show temperature in the Indian Ocean"
    assert [message["role"] for message in stored["messages"]] == ["user", "assistant"]
    assert stored["messages"][1]["result"]["records"] == []
    assert db.delete_thread(thread["id"]) is True
    assert db.get_thread(thread["id"]) is None


def test_successful_query_response_with_dates_round_trips_through_history(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOATCHAT_DB_PATH", str(tmp_path / "floatchat.db"))
    db.init_db()
    thread = db.create_thread("Temperature profiles")
    response = QueryResponse(
        prompt="Show temperature profiles between 2023-01-01 and 2023-03-01",
        filters=QueryFilters(
            parameters=["TEMP"],
            date_range=DateRange(start=date(2023, 1, 1), end=date(2023, 3, 1)),
        ),
        retrieved_at="2026-12-14T10:00:00Z",
        profiles_count=2,
        observations_count=3,
        records=[
            {
                "float_id": "5901234",
                "latitude": np.float64(-37.0),
                "longitude": np.float64(161.07),
                "temp": np.float32(15.768),
                "pres": np.int64(5),
                "timestamp": pd.Timestamp("2023-01-15T12:00:00Z"),
            }
        ],
    )

    db.add_message(
        thread["id"],
        "assistant",
        "Retrieved 3 observations across 2 profiles.",
        response.model_dump(mode="python"),
    )
    stored = db.get_thread(thread["id"])
    saved = stored["messages"][0]["result"]

    assert saved["filters"]["date_range"]["start"] == "2023-01-01"
    assert saved["filters"]["date_range"]["end"] == "2023-03-01"
    assert saved["profiles_count"] == 2
    assert saved["records"][0]["latitude"] == -37.0
    assert isinstance(saved["records"][0]["pres"], int)


def test_add_message_normalizes_datetime_and_raises_for_unknown_objects(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOATCHAT_DB_PATH", str(tmp_path / "floatchat.db"))
    db.init_db()
    thread = db.create_thread("Date normalization")

    saved = db.add_message(
        thread["id"],
        "assistant",
        "Query response",
        {
            "start": date(2023, 1, 1),
            "retrieved_at": datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc),
            "numpy_value": np.float32(12.5),
        },
    )
    assert saved["result"]["start"] == "2023-01-01"
    assert saved["result"]["retrieved_at"] == "2026-12-14T10:00:00+00:00"
    assert saved["result"]["numpy_value"] == 12.5

    class UnsupportedResultValue:
        pass

    with pytest.raises(ValueError, match="Could not serialize query result"):
        db.add_message(
            thread["id"],
            "assistant",
            "Unsupported response",
            {"unsupported": UnsupportedResultValue()},
        )

    stored = db.get_thread(thread["id"])
    assert len(stored["messages"]) == 1


def test_search_area_intersects_country_eez_with_ocean(monkeypatch):
    async def ocean_geometry(_ocean):
        return box(0, 0, 20, 20)

    async def country_geometry(_country):
        return box(10, 10, 30, 30)

    monkeypatch.setattr(geography, "_ocean_geometry", ocean_geometry)
    monkeypatch.setattr(geography, "_country_eez_geometry", country_geometry)

    area = asyncio.run(geography.search_area("Indian Ocean", "India"))

    assert area.bounds == (10.0, 10.0, 20.0, 20.0)
    assert area.geometry.covers(box(12, 12, 18, 18))
    assert not area.geometry.covers(box(2, 2, 3, 3))


def test_date_search_workflow_filters_by_selected_country_and_saves_history(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOATCHAT_DB_PATH", str(tmp_path / "floatchat.db"))
    db.init_db()
    search_geometry = Polygon([(60, 0), (100, 0), (60, 30), (60, 0)])

    async def fake_search_area(ocean, country):
        assert ocean == "Indian Ocean"
        assert country == "India"
        return SearchArea(search_geometry, (60.0, 0.0, 100.0, 30.0))

    async def fake_fetch_profiles(_filters):
        return [
            {
                "_id": "5901234_1",
                "timestamp": "2023-01-15T00:00:00Z",
                "geolocation": {"type": "Point", "coordinates": [70, 5]},
                "data": [[15.0], [10.0]],
                "data_info": [
                    ["temperature", "pressure"],
                    ["units", "data_keys_mode"],
                    [["degree_Celsius", "D"], ["decibar", "D"]],
                ],
            },
            {
                "_id": "5901235_1",
                "timestamp": "2023-01-15T00:00:00Z",
                "geolocation": {"type": "Point", "coordinates": [90, 25]},
                "data": [[18.0], [10.0]],
                "data_info": [
                    ["temperature", "pressure"],
                    ["units", "data_keys_mode"],
                    [["degree_Celsius", "D"], ["decibar", "D"]],
                ],
            },
        ], "2026-12-14T10:00:00Z"

    monkeypatch.setattr("app.main.search_area", fake_search_area)
    monkeypatch.setattr("app.main.fetch_profiles", fake_fetch_profiles)

    with TestClient(app) as client:
        thread = client.post("/api/threads", json={"title": "Date-range search"}).json()
        initial = client.post(
            f"/api/threads/{thread['id']}/query",
            json={"prompt": "Show temperature profiles between 2023-01-01 and 2023-03-01"},
        ).json()
        assert initial["workflow"]["step"] == "ocean"

        ocean_step = client.post(
            f"/api/threads/{thread['id']}/query",
            json={"prompt": "Indian Ocean"},
        ).json()
        assert ocean_step["workflow"]["step"] == "country"

        completed = client.post(
            f"/api/threads/{thread['id']}/query",
            json={"prompt": "India"},
        ).json()
        history = client.get(f"/api/threads/{thread['id']}").json()

    assert completed["filters"]["ocean"] == "Indian Ocean"
    assert completed["filters"]["country"] == "India"
    assert len(completed["records"]) == 1
    assert completed["records"][0]["float_id"] == "5901234"
    assert history["title"] == "Show temperature profiles between 2023-01-01 and 2023-03-01"
    assert history["messages"][-1]["result"]["records"] == completed["records"]
    assert history["messages"][1]["result"]["workflow"]["step"] == "ocean"
