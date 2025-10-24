1. Run the Server Locally

- Start a PowerShell terminal
  cd "C:\path\to\your\project"

- (Optional) Create and activate a virtual environment
  python -m venv .venv
  .\.venv\Scripts\Activate.ps1

- Install dependencies
  pip install -r requirements.txt

- Set environment variables (required)
  $env:AGROMONITORING_API_KEY = "YOUR_API_KEY"
  # Optional if using a custom path
  # $env:POLYGON_JSON_PATH = "polygon.json"

- Run the server
  uvicorn app:app --host 127.0.0.1 --port 8000 --reload

Expected output:

INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)

2. Test the MCP Endpoint

Open a second PowerShell window to send requests.

- Health Check
  curl http://127.0.0.1:8000/

Response:

{"status": "ok"}

- Initialize Session

  This creates a new MCP session and returns a session ID in the headers.

  $initBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'
  $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8000/mcp" -Method POST -ContentType "application/json" -Body $initBody
  $SID = $resp.Headers["mcp-session-id"]
  $SID

Example output:

8a4b1d92fa814fb2846f3a28efb2d2f3

- List Tools
  $headers = @{
    "Content-Type"         = "application/json"
    "Mcp-Session-Id"       = $SID
    "Mcp-Protocol-Version" = "2025-03-26"
  }
  $listBody = '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'
  Invoke-WebRequest -Uri "http://127.0.0.1:8000/mcp" -Method POST -Headers $headers -Body $listBody | Select-Object -ExpandProperty Content

Response:

{
  "jsonrpc": "2.0",
  "result": {
    "tools": [
      {
        "name": "agro-get",
        "description": "Fetch NDVI history, soil, accumulated metrics, UVI, current weather and 5-day forecast for an AgroMonitoring polygon (centers read from polygon.json)."
      }
    ]
  },
  "id": 2
}

- Call the Agro Tool

  Use one of your polygon IDs from polygon.json, e.g. 68891902c2d63e765638cca8

  $start = [int][double]::Parse((Get-Date).AddDays(-30).ToUniversalTime() -as [DateTimeOffset]).ToUnixTimeSeconds()
  $end   = [int][double]::Parse((Get-Date).ToUniversalTime() -as [DateTimeOffset]).ToUnixTimeSeconds()
  $callBody = '{"jsonrpc":"2.0","id":"3","method":"tools/call","params":{"name":"agro-get","arguments":{"polygon_id":"68891902c2d63e765638cca8","start_unix":' + $start + ',"end_unix":' + $end + ',"units":"metric","ndvi_filters":{"clouds_max":30}}}}'
  Invoke-WebRequest -Uri "http://127.0.0.1:8000/mcp" -Method POST -Headers $headers -Body $callBody | Select-Object -ExpandProperty Content

Response includes a JSON bundle with:
- ndvi_history
- soil.current and soil.history
- uvi.current
- accumulated.temperature and accumulated.precipitation
- weather.current and weather.forecast_5day_3h

3. Stop the Server

Return to the PowerShell window running Uvicorn and press:

Ctrl + C

Notes

- Set AGROMONITORING_API_KEY before calling the tool.
- polygon.json must contain your polygons and their centers (or valid geo_json). You can override the file path with POLYGON_JSON_PATH.
- Always call initialize first; later requests must include:
  - Mcp-Session-Id header (from initialize)
  - Mcp-Protocol-Version: 2025-03-26
- The server supports JSON-RPC batch requests (array of request objects).
Tool Reference

- Tool name: `agro-get`
- Description: Fetch NDVI history, soil, accumulated temperature/precipitation, UVI, and weather for a polygon in `polygon.json`.

Inputs (JSON):
- `polygon_id` (string, required): ID present in `polygon.json`.
- `start_unix` (integer, optional): Start of window (UTC, UNIX seconds). Defaults to 30 days ago.
- `end_unix` (integer, optional): End of window (UTC, UNIX seconds). Defaults to now.
- `units` (string, optional): `standard` | `metric` | `imperial` (used for weather). Default `metric`.
- `ndvi_filters` (object, optional): `{ clouds_max?: number, coverage_min?: number, type?: "l8"|"s2" }`.
- `accum_threshold_k` (number, optional): Kelvin threshold for accumulated temperature endpoint.

Response (content.text JSON bundle):
- `polygon_id`: string
- `time_window`: { `start_unix`, `end_unix` }
- `center`: { `lat`, `lon` } | null
- `units`: string
- `ndvi_history`: array | error object
- `soil`: { `current`: object|error, `history`: array|error }
- `uvi`: { `current`: object|error }
- `accumulated`: { `temperature`: array|error, `precipitation`: array|error }
- `weather`: { `current`: object|error, `forecast_5day_3h`: object|error }
- `_meta`: includes source endpoint references and `center_source`.

Errors
- Upstream/API errors are embedded as objects with `_error`, `_status`, and `details`.
- If session is not initialized or invalid, server returns JSON-RPC errors (-32000/-32001).
- Missing `polygon_id` yields JSON-RPC -32602.
- Missing `AGROMONITORING_API_KEY` returns a textual message in result content.