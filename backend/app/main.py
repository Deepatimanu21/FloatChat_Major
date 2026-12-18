import io
from datetime import datetime, timezone

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from .argovis import ARGOVIS_BASE_URL, ArgovisError, fetch_profiles
from .geography import GeographyError, OCEANS, search_area
from .models import (
    ChatMessage,
    CsvExportRequest,
    PromptRequest,
    QueryFilters,
    QueryResponse,
    Region,
    ThreadCreate,
    ThreadDetail,
    ThreadSummary,
)
from .processing import process_profiles
from .query_parser import understand_prompt
from .db import add_message, create_thread, delete_thread, get_thread, init_db, list_threads


app = FastAPI(title="FloatChat API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
)

init_db()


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
    if bool(filters.ocean) != bool(filters.country):
        raise HTTPException(status_code=422, detail="Choose both an ocean and a country for an EEZ search.")
    if filters.ocean and filters.region:
        raise HTTPException(status_code=422, detail="Choose either a country EEZ or explicit geographic bounds, not both.")
    if filters.date_range and filters.date_range.start > filters.date_range.end:
        raise HTTPException(status_code=422, detail="Start date must not be after end date.")
    if filters.pressure_range and filters.pressure_range.min > filters.pressure_range.max:
        raise HTTPException(status_code=422, detail="Minimum pressure must not exceed maximum pressure.")


async def _run_query(prompt: str, filters: QueryFilters) -> QueryResponse:
    _validate_filters(filters)
    spatial_geometry = None
    if filters.ocean and filters.country:
        try:
            area = await search_area(filters.ocean, filters.country)
        except GeographyError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if area.geometry is None or area.bounds is None:
            return QueryResponse(
                prompt=prompt,
                filters=filters,
                retrieved_at=datetime.now(timezone.utc).isoformat(),
                message=f"No EEZ waters for {filters.country} intersect the {filters.ocean}.",
            )
        west, south, east, north = area.bounds
        try:
            filters.region = Region(
                latitude_min=south,
                latitude_max=north,
                longitude_min=west,
                longitude_max=east,
            )
        except ValueError as exc:
            raise HTTPException(status_code=502, detail="The selected EEZ boundary has invalid coordinates.") from exc
        spatial_geometry = area.geometry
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

    records, profile_count, observation_count = process_profiles(
        profiles, filters, spatial_geometry=spatial_geometry
    )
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


def _workflow_response(
    original_prompt: str,
    filters: QueryFilters,
    step: str,
    ocean: str | None = None,
    message: str | None = None,
) -> QueryResponse:
    workflow: dict[str, object] = {
        "step": step,
        "original_prompt": original_prompt,
        "filters": filters.model_dump(mode="python"),
    }
    if ocean:
        workflow["ocean"] = ocean
    return QueryResponse(
        prompt=original_prompt,
        filters=filters,
        retrieved_at=datetime.now(timezone.utc).isoformat(),
        message=message
        or (
            "Choose an ocean to narrow this date range."
            if step == "ocean"
            else f"Which country’s EEZ should I search in the {ocean}?"
        ),
        workflow=workflow,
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


@app.get("/api/threads", response_model=list[ThreadSummary])
async def threads() -> list[dict]:
    return list_threads()


@app.post("/api/threads", response_model=ThreadDetail)
async def create_chat_thread(request: ThreadCreate) -> dict:
    return create_thread(request.title)


@app.get("/api/threads/{thread_id}", response_model=ThreadDetail)
async def thread_detail(thread_id: str) -> dict:
    thread = get_thread(thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Thread was not found.")
    return thread


@app.delete("/api/threads/{thread_id}")
async def remove_chat_thread(thread_id: str) -> dict[str, bool]:
    if not delete_thread(thread_id):
        raise HTTPException(status_code=404, detail="Thread was not found.")
    return {"deleted": True}


@app.post("/api/threads/{thread_id}/query", response_model=QueryResponse)
async def query_thread(thread_id: str, request: PromptRequest) -> QueryResponse:
    thread = get_thread(thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Thread was not found.")
    previous_workflow = next(
        (
            message["result"].get("workflow")
            for message in reversed(thread["messages"])
            if message["role"] == "assistant"
            and isinstance(message.get("result"), dict)
            and isinstance(message["result"].get("workflow"), dict)
        ),
        None,
    )
    add_message(
        thread_id,
        "user",
        request.prompt,
        update_thread_title=not bool(previous_workflow),
    )

    if previous_workflow and previous_workflow.get("step") == "ocean":
        answer = " ".join(request.prompt.strip().lower().split())
        answer = answer if answer.endswith(" ocean") else f"{answer} ocean"
        selected_ocean = next(
            (ocean for ocean in OCEANS if ocean.lower() == answer),
            None,
        )
        original_prompt = str(previous_workflow.get("original_prompt", ""))
        filters = QueryFilters.model_validate(previous_workflow.get("filters", {}))
        if selected_ocean is None:
            result = _workflow_response(
                original_prompt,
                filters,
                "ocean",
                message=f"Select one of the listed oceans: {', '.join(OCEANS)}.",
            )
        else:
            filters.ocean = selected_ocean
            result = _workflow_response(
                original_prompt,
                filters,
                "country",
                ocean=selected_ocean,
            )
    elif previous_workflow and previous_workflow.get("step") == "country":
        original_prompt = str(previous_workflow.get("original_prompt", ""))
        filters = QueryFilters.model_validate(previous_workflow.get("filters", {}))
        country = request.prompt.strip()
        if country.lower().startswith(("near ", "around ")):
            country = country.split(" ", 1)[1].strip()
        if not country:
            result = _workflow_response(
                original_prompt,
                filters,
                "country",
                ocean=str(previous_workflow.get("ocean", "")),
                message="Enter a country name to search its EEZ.",
            )
        else:
            filters.country = country
            result = await _run_query(original_prompt, filters)
    else:
        filters = understand_prompt(request.prompt)
        if (
            filters.date_range
            and not filters.region
            and not filters.float_id
            and not filters.clarification
            and not filters.unsupported
        ):
            result = _workflow_response(request.prompt, filters, "ocean")
        else:
            result = await _run_query(request.prompt, filters)

    result_payload = result.model_dump(mode="python")
    if result.message:
        assistant_content = result.message
    elif result.records:
        assistant_content = (
            f"Retrieved {result.observations_count} observations across "
            f"{result.profiles_count} profiles."
        )
    else:
        assistant_content = "No matching observations were found."
    add_message(thread_id, "assistant", assistant_content, result_payload)
    return result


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
