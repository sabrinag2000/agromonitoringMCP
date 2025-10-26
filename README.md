MCP Weather + AgroMonitoring

Overview
- FastAPI service that fetches NDVI (by polygon id), soil moisture, accumulated precipitation, and current weather from AgroMonitoring.
- Two interfaces:
  - REST: POST `/agro_stats`
  - MCP-style JSON-RPC over HTTP: POST `/mcp` with `initialize`, `tools/list`, `tools/call` (tool: `get-agro-stats`).

Requirements
- Python 3.10+
- Dependencies: `pip install -r requirements.txt`
- Env vars in `.env`:
  - `AGROMONITORING_API_KEY=<your_api_key>`
  - `PORT=3000` (optional)

Run
- PowerShell:
  - `./venv/Scripts/Activate.ps1` (if using a venv)
  - `pip install -r requirements.txt`
  - `python app.py`
- Health check: `Invoke-RestMethod http://localhost:3000/`

REST: /agro_stats
- Body fields:
  - `id` (string): AgroMonitoring polygon id (for NDVI)
  - `lat` (number), `lon` (number)
  - `start`, `end` (optional; unix seconds or ISO `YYYY-MM-DD`). Defaults to last 30 days.
- Example (PowerShell):
  - `$body = @{ id="<polygon_id>"; lat=40.7128; lon=-74.0060; start="2025-09-24"; end="2025-10-24" } | ConvertTo-Json`
  - `Invoke-RestMethod -Uri http://localhost:3000/agro_stats -Method Post -ContentType "application/json" -Body $body`

MCP over HTTP: /mcp
- Initialize:
  - `$init = @{ jsonrpc="2.0"; id=1; method="initialize"; params=@{} } | ConvertTo-Json`
  - `$initResp = Invoke-WebRequest -Uri http://localhost:3000/mcp -Method Post -ContentType "application/json" -Body $init`
  - `$session = $initResp.Headers["mcp-session-id"]`
- List tools:
  - `$list = @{ jsonrpc="2.0"; id=2; method="tools/list" } | ConvertTo-Json`
  - `Invoke-RestMethod -Uri http://localhost:3000/mcp -Method Post -ContentType "application/json" -Headers @{ "Mcp-Session-Id" = $session } -Body $list`
- Call tool (`get-agro-stats`):
  - `$args = @{ id="<polygon_id>"; lat=40.7128; lon=-74.0060 }`
  - `$call = @{ jsonrpc="2.0"; id=3; method="tools/call"; params=@{ name="get-agro-stats"; arguments=$args } } | ConvertTo-Json -Depth 10`
  - `Invoke-RestMethod -Uri http://localhost:3000/mcp -Method Post -ContentType "application/json" -Headers @{ "Mcp-Session-Id" = $session } -Body $call`
- Result content is structured: `{ "content": [ { "type": "json", "json": { ... } } ] }`.

Troubleshooting
- NDVI requires a valid polygon id with imagery coverage for the time window; if unavailable, the response includes `ndvi.error` and still returns 200.
- Soil/history may be missing for some coordinates; fields can be `None` or empty.
- Verify API key: `iwr -UseBasicParsing "https://api.agromonitoring.com/agro/1.0/polygons?appid=$env:AGROMONITORING_API_KEY" | select -ExpandProperty Content`
- Install deps if you see `ModuleNotFoundError`: `pip install -r requirements.txt`

Deploy (Render)
- `render.yaml` starts the app with: `uvicorn app:app --host 0.0.0.0 --port $PORT`
