# FloatChat

FloatChat is a first-phase natural-language interface for retrieving real Argo profile observations from the Argovis API. It uses a deliberately conservative parser rather than an LLM: the parser accepts known filters, validates them, and asks for clarification instead of inventing geographic boundaries or interpreting depth as pressure.

## What is implemented

- Responsive Next.js/TypeScript interface for natural-language searches, live results, filter summaries, and CSV export.
- FastAPI endpoints for health, query understanding, natural-language search, structured filter search, and CSV export.
- Argovis `/argo` integration for profile/date searches, bounding boxes, radius searches, core temperature/salinity/pressure values, and vertical pressure ranges.
- Pandas-based profile flattening, missing-value handling, local date/location/float/pressure validation, exact duplicate removal, profile/observation counts, and a visible result cap.
- Client-side table pagination over the capped result set.
- Focused parser and processing tests.

## Argovis API facts and limitations

The implementation was built against the live OpenAPI document at <https://argovis-api.colorado.edu/docs/> (`/api-docs`) and a live `/argo` request.

- `/argo` returns a JSON array of profile documents; `/argo/meta` returns profile metadata. `/ping` is the documented liveness endpoint.
- `/argo` documents `startDate`/`endDate` (ISO 8601 UTC), `box` (JSON `[[west,south],[east,north]]`), `polygon`, `center` plus `radius`, `platform`, `id`, `data`, and `verticalRange`. The app uses only `box`, `center`/`radius`, `platform`, dates, `data`, and `verticalRange`.
- Core measurement keys in the API are `temperature`, `salinity`, and `pressure`; these are mapped to the UI/parser labels TEMP, PSAL, and PRES. API profile `data` arrays are associated with measurement names and units in `data_info`.
- The profile schema includes `_id`, `timestamp`, GeoJSON `geolocation`, `data`, `data_info`, and metadata references. Pressure in the live sample is reported in `decibar`.
- The OpenAPI document declares no required authentication and no pagination or page-size parameter. FloatChat caps the returned observation rows locally (default 500, maximum 5,000) and states that limitation; it does not claim that the upstream request was paginated. A broad Argovis search may still produce a large upstream response.
- A named ocean/sea is not an Argovis query parameter. FloatChat asks for explicit coordinates instead of applying an undocumented boundary. Point searches require a user-supplied radius.
- Argovis exposes a vertical range in pressure/depth as appropriate for the dataset. FloatChat maps explicit pressure ranges to dbar; it does not convert or interpret a depth in metres as dbar.
- API 404 responses containing an empty JSON array are treated as no matching profiles. Other upstream errors and malformed responses are surfaced to the user.

## Requirements

- Python 3.10+
- Node.js 20+
- Network access to `https://argovis-api.colorado.edu`

## Run locally

### Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload
```

The API is available at `http://localhost:8000`; interactive backend docs are at `http://localhost:8000/docs`.

### Frontend

In another terminal:

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local
npm run dev
```

Open `http://localhost:3000`. To use another backend URL, set `NEXT_PUBLIC_API_BASE_URL` in `frontend/.env.local`.

## API routes

- `GET /api/health`
- `POST /api/understand` with `{"prompt":"..."}`
- `POST /api/query` with `{"prompt":"..."}`
- `POST /api/data` with a validated structured `QueryFilters` object
- `POST /api/export/csv` with `{"records":[...]}`

## Tests

```powershell
cd backend
python -m pytest
```

## Not included in this phase

LLMs, agent workflows, RAG, predictive models, maps/globes, authentication, and true upstream pagination are not implemented. Natural-language understanding is deterministic and intentionally limited to documented filters. The app does not infer unnamed geographic boxes or convert pressure to depth.
