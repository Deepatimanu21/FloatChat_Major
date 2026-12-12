import io
from datetime import datetime, timezone

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from .argovis import ARGOVIS_BASE_URL, ArgovisError, fetch_profiles
from .models import CsvExportRequest, PromptRequest, QueryFilters, QueryResponse
from .processing import process_profiles
from .query_parser import understand_prompt


app = FastAPI(title="FloatChat API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def _validate_filters(filters: QueryFilters) -> None:
    region = filters.region
    if region:
        bbox_values = (
            region.latitude_min,
            region.latitude_max,
            region.longitude_min,
            region.longitude_max,
        )
        bbox_supplied = any(value is not None for value in bbox_values)
        point_values = (region.center_latitude, region.center_longitude, region.radius_km)
        point_supplied = any(value is not None for value in point_values)
        if bbox_supplied and point_supplied:
            raise HTTPException(status_code=422, detail="Choose either a bounding box or a radius search, not both.")
        if bbox_supplied and any(value is None for value in bbox_values):
            raise HTTPException(status_code=422, detail="A bounding box requires minimum and maximum latitude and longitude.")
        if bbox_supplied and (
            region.latitude_min > region.latitude_max or region.longitude_min > region.longitude_max
        ):
            raise HTTPException(status_code=422, detail="Bounding-box minimums must not exceed maximums.")
        if point_supplied and any(value is None for value in point_values) and not filters.clarification:
            raise HTTPException(status_code=422, detail="A point search requires latitude, longitude, and a radius in kilometres.")
        if not bbox_supplied and not point_supplied and not region.name:
            raise HTTPException(status_code=422, detail="A region must include explicit bounds or a coordinate and radius.")
        if region.name and not bbox_supplied and not point_supplied:
            filters.clarification = filters.clarification or (
                "Argovis does not provide a named-ocean/sea filter. Supply explicit latitude and longitude bounds "
                "instead of relying on an assumed geographic definition."
            )
    if filters.date_range and filters.date_range.start > filters.date_range.end:
        raise HTTPException(status_code=422, detail="Start date must not be after end date.")
    if filters.pressure_range and filters.pressure_range.min > filters.pressure_range.max:
        raise HTTPException(status_code=422, detail="Minimum pressure must not exceed maximum pressure.")


async def _run_query(prompt: str, filters: QueryFilters) -> QueryResponse:
    _validate_filters(filters)
    if not any((filters.date_range, filters.region, filters.float_id)):
        filters.clarification = filters.clarification or (
            "Add a date range, explicit geographic bounds, or a float ID. FloatChat will not make an "
            "unbounded global request because Argovis does not document pagination."
        )
    if filters.clarification or filters.unsupported:
        return QueryResponse(
            prompt=prompt,
            filters=filters,
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            message=filters.clarification or "; ".join(filters.unsupported),
        )
    try:
        profiles, retrieved_at = await fetch_profiles(filters)
    except ArgovisError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    records, profile_count, observation_count = process_profiles(profiles, filters)
    truncated = observation_count > filters.max_records
    message = None
    if not records:
        message = "Argovis returned no observations matching these filters."
    elif truncated:
        message = (
            f"Showing at most {filters.max_records} observations. Argovis does not document pagination; "
            "this local limit does not mean the upstream search was paginated."
        )
    return QueryResponse(
        prompt=prompt,
        filters=filters,
        retrieved_at=retrieved_at,
        profiles_count=profile_count,
        observations_count=observation_count,
        records=records,
        truncated=truncated,
        message=message,
    )


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "data_source": ARGOVIS_BASE_URL}


@app.post("/api/understand", response_model=QueryFilters)
async def understand(request: PromptRequest) -> QueryFilters:
    return understand_prompt(request.prompt)


@app.post("/api/query", response_model=QueryResponse)
async def query(request: PromptRequest) -> QueryResponse:
    filters = understand_prompt(request.prompt)
    return await _run_query(request.prompt, filters)


@app.post("/api/data", response_model=QueryResponse)
async def search_data(filters: QueryFilters) -> QueryResponse:
    return await _run_query("Structured filter search", filters)


@app.post("/api/export/csv")
async def export_csv(request: CsvExportRequest) -> StreamingResponse:
    if not request.records:
        raise HTTPException(status_code=422, detail="There are no observations to export.")
    frame = pd.DataFrame(request.records)
    for column in frame.select_dtypes(include=["object"]).columns:
        frame[column] = frame[column].map(
            lambda value: f"'{value}" if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value
        )
    output = io.StringIO()
    frame.to_csv(output, index=False)
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="floatchat-observations.csv"'},
    )
