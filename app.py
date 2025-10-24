import os
import uuid
import json
import time
import asyncio
from typing import Any, Dict, List, Optional, Union

import httpx
from fastapi import FastAPI, Header, Request, Response

"""
This MCP-compatible FastAPI app exposes one tool: `agro-get`.
It fetches NDVI history, soil (current+history), accumulated temperature/precip,
UVI (current), current weather and 5-day forecast.

This "file-backed" version loads polygon center (lat/lon) from a local
polygon.json file instead of calling the polygons API.

Expected file format (matches what you provided):
{
  "polygons": [
    {
      "id": "...",
      "name": "...",
      "center": {"lat": -17.0166606, "lon": -50.1371842},
      "area_ha": 23.0497,
      "geo_json": {...}
    },
    ...
  ]
}
"""

app = FastAPI(title="Python FastAPI MCP Server (Agro file)", version="1.2.0")
SESSION_ID: Optional[str] = None

API_BASE = "https://api.agromonitoring.com/agro/1.0"

POLYGON_FILE = os.getenv("POLYGON_JSON_PATH", "polygon.json")  # customize path via env if needed

# ---------- JSON-RPC helpers ----------
def jsonrpc_error(id_value: Optional[Union[int, str]], code: int, message: str, data: Optional[Any] = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"jsonrpc": "2.0", "error": {"code": code, "message": message}, "id": id_value}
    if data is not None:
        err["error"]["data"] = data
    return err

def jsonrpc_result(id_value: Optional[Union[int, str]], result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "result": result, "id": id_value}

# ---------- small time helpers ----------
def now_unix() -> int:
    return int(time.time())

def default_window(days: int = 30) -> tuple[int, int]:
    end = now_unix()
    start = end - days * 24 * 3600
    return start, end

# ---------- HTTP helper with error capture ----------
async def safe_get_json(client: httpx.AsyncClient, url: str, params: Dict[str, Any]) -> Any:
    try:
        r = await client.get(url, params=params)
        if r.status_code == 200:
            try:
                return r.json()
            except json.JSONDecodeError:
                return {"_error": f"Non-JSON response from {url}", "_status": r.status_code, "_text": r.text}
        else:
            try:
                err = r.json()
            except json.JSONDecodeError:
                err = {"message": r.text}
            return {"_error": url, "_status": r.status_code, "details": err}
    except Exception as e:
        return {"_error": f"Request failed for {url}", "details": str(e)}

# ---------- load polygon center from file ----------
def find_center_in_file(polygon_id: str) -> Optional[Dict[str, float]]:
    """
    Loads POLYGON_FILE and returns {'lat':..., 'lon':...} for the given polygon_id.
    Falls back to center from geo_json if needed (not necessary if your file already has center).
    """
    if not os.path.exists(POLYGON_FILE):
        return None
    try:
        with open(POLYGON_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None

    polys = data.get("polygons") if isinstance(data, dict) else None
    if not isinstance(polys, list):
        return None

    for p in polys:
        if p.get("id") == polygon_id:
            c = p.get("center")
            if isinstance(c, dict) and "lat" in c and "lon" in c:
                return {"lat": float(c["lat"]), "lon": float(c["lon"])}

            # Fallback: try to compute centroid-ish from geo_json coordinates (rough)
            gj = p.get("geo_json", {})
            try:
                coords = gj.get("geometry", {}).get("coordinates", [[]])[0]
                if coords:
                    # coords are [lon, lat]; compute simple average
                    lons = [xy[0] for xy in coords]
                    lats = [xy[1] for xy in coords]
                    return {"lat": sum(lats) / len(lats), "lon": sum(lons) / len(lons)}
            except Exception:
                pass
    return None

# ---------- health ----------
@app.get("/")
async def health() -> Dict[str, str]:
    return {"status": "ok"}

# ---------- MCP endpoint ----------
@app.post("/mcp")
async def mcp_endpoint(
    request: Request,
    response: Response,
    mcp_session_id: Optional[str] = Header(default=None, alias="Mcp-Session-Id"),
    mcp_protocol_version: Optional[str] = Header(default=None, alias="Mcp-Protocol-Version"),
):
    global SESSION_ID

    # Parse JSON-RPC batch/single
    try:
        body = await request.json()
    except Exception as e:
        return jsonrpc_error(None, -32700, "Parse error", str(e))

    is_batch = isinstance(body, list)
    messages: List[Dict[str, Any]] = body if is_batch else [body]
    results: List[Dict[str, Any]] = []

    for message in messages:
        if not isinstance(message, dict):
            results.append(jsonrpc_error(None, -32600, "Invalid Request"))
            continue

        msg_id = message.get("id")
        method = message.get("method")
        params = message.get("params", {}) or {}

        # Initialize session
        if method == "initialize":
            SESSION_ID = uuid.uuid4().hex
            response.headers["mcp-session-id"] = SESSION_ID
            init_result = {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "python-fastapi-mcp", "version": "1.2.0"},
            }
            results.append(jsonrpc_result(msg_id, init_result))
            continue

        # Require session
        if not SESSION_ID:
            results.append(jsonrpc_error(msg_id, -32000, "Server not initialized"))
            continue
        if mcp_session_id is None or mcp_session_id != SESSION_ID:
            results.append(jsonrpc_error(msg_id, -32001, "Session not found or invalid"))
            continue

        # List tools
        if method == "tools/list":
            tools_payload = {
                "tools": [
                    {
                        "name": "agro-get",
                        "description": "Fetch NDVI history, soil, accumulated metrics, UVI, current weather and 5-day forecast for an AgroMonitoring polygon (centers read from polygon.json).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "polygon_id": {"type": "string", "description": "AgroMonitoring polygon ID (must be present in polygon.json)"},
                                "start_unix": {"type": "integer", "description": "UNIX start (UTC). Default: 30 days ago"},
                                "end_unix": {"type": "integer", "description": "UNIX end (UTC). Default: now"},
                                "units": {"type": "string", "enum": ["standard", "metric", "imperial"], "default": "metric"},
                                "ndvi_filters": {
                                    "type": "object",
                                    "properties": {
                                        "clouds_max": {"type": "integer"},
                                        "coverage_min": {"type": "integer"},
                                        "type": {"type": "string", "enum": ["l8", "s2"]}
                                    }
                                },
                                "accum_threshold_k": {"type": "number", "description": "Optional Kelvin threshold for accumulated temp"}
                            },
                            "required": ["polygon_id"]
                        }
                    }
                ]
            }
            results.append(jsonrpc_result(msg_id, tools_payload))
            continue

        # Call tool
        if method == "tools/call":
            name: str = params.get("name")
            arguments: Dict[str, Any] = params.get("arguments", {}) or {}

            if name != "agro-get":
                results.append(jsonrpc_error(msg_id, -32601, "Tool not found"))
                continue

            api_key = os.getenv("AGROMONITORING_API_KEY")
            if not api_key:
                results.append(jsonrpc_result(msg_id, {"content": [{"type": "text", "text": "Set AGROMONITORING_API_KEY env var."}]}))
                continue

            polygon_id = arguments.get("polygon_id")
            if not isinstance(polygon_id, str) or not polygon_id:
                results.append(jsonrpc_error(msg_id, -32602, "Invalid params: 'polygon_id' required"))
                continue

            start_unix = arguments.get("start_unix")
            end_unix = arguments.get("end_unix")
            if not isinstance(start_unix, int) or not isinstance(end_unix, int):
                start_unix, end_unix = default_window(30)

            units = arguments.get("units") or "metric"
            ndvi_filters = arguments.get("ndvi_filters") or {}
            accum_threshold_k = arguments.get("accum_threshold_k")  # optional

            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    # 1) Read center from polygon.json
                    center = find_center_in_file(polygon_id)

                    ndvi_params = {
                        "polyid": polygon_id,
                        "start": start_unix,
                        "end": end_unix,
                        "appid": api_key,
                        **({k: v for k, v in ndvi_filters.items() if v is not None})
                    }
                    acc_temp_params = {"polyid": polygon_id, "start": start_unix, "end": end_unix, "appid": api_key}
                    if accum_threshold_k is not None:
                        acc_temp_params["threshold"] = accum_threshold_k

                    reqs = [
                        safe_get_json(client, f"{API_BASE}/ndvi/history", ndvi_params),
                        safe_get_json(client, f"{API_BASE}/soil", {"polyid": polygon_id, "appid": api_key}),
                        safe_get_json(client, f"{API_BASE}/soil/history", {"polyid": polygon_id, "start": start_unix, "end": end_unix, "appid": api_key}),
                        safe_get_json(client, f"{API_BASE}/uvi", {"polyid": polygon_id, "appid": api_key}),
                        safe_get_json(client, f"{API_BASE}/weather/history/accumulated_temperature", acc_temp_params),
                        safe_get_json(client, f"{API_BASE}/weather/history/accumulated_precipitation", {"polyid": polygon_id, "start": start_unix, "end": end_unix, "appid": api_key}),
                    ]

                    # Weather requires lat/lon (we get it from file)
                    if center:
                        lat, lon = center["lat"], center["lon"]
                        reqs.append(safe_get_json(client, f"{API_BASE}/weather", {"lat": lat, "lon": lon, "appid": api_key, "units": units}))
                        reqs.append(safe_get_json(client, f"{API_BASE}/weather/forecast", {"lat": lat, "lon": lon, "appid": api_key, "units": units}))
                    else:
                        reqs.append({"_error": f"Polygon center not found in {POLYGON_FILE}"})
                        reqs.append({"_error": f"Polygon center not found in {POLYGON_FILE}"})

                    (ndvi_hist,
                     soil_current,
                     soil_history,
                     uvi_current,
                     acc_temp,
                     acc_precip,
                     weather_current,
                     weather_forecast) = await asyncio.gather(*reqs)

                    bundle = {
                        "polygon_id": polygon_id,
                        "time_window": {"start_unix": start_unix, "end_unix": end_unix},
                        "center": center,
                        "units": units,
                        "ndvi_history": ndvi_hist,
                        "soil": {"current": soil_current, "history": soil_history},
                        "uvi": {"current": uvi_current},
                        "accumulated": {"temperature": acc_temp, "precipitation": acc_precip},
                        "weather": {"current": weather_current, "forecast_5day_3h": weather_forecast},
                        "_meta": {
                            "center_source": POLYGON_FILE,
                            "sources": {
                                "ndvi_history": f"{API_BASE}/ndvi/history",
                                "soil_current": f"{API_BASE}/soil",
                                "soil_history": f"{API_BASE}/soil/history",
                                "uvi_current": f"{API_BASE}/uvi",
                                "accum_temp": f"{API_BASE}/weather/history/accumulated_temperature",
                                "accum_precip": f"{API_BASE}/weather/history/accumulated_precipitation",
                                "weather_current": f"{API_BASE}/weather",
                                "weather_forecast": f"{API_BASE}/weather/forecast"
                            }
                        }
                    }

                    results.append(jsonrpc_result(msg_id, {"content": [{"type": "text", "text": json.dumps(bundle, ensure_ascii=False)}]}))
                    continue

            except Exception as e:
                results.append(jsonrpc_result(msg_id, {"content": [{"type": "text", "text": f"Error: {str(e)}"}]}))
                continue

        # Unknown method
        results.append(jsonrpc_error(msg_id, -32601, "Method not found"))

    return results if is_batch else results[0]
