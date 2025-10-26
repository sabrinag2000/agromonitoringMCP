# app.py
import os
import json
import time
import asyncio
from typing import Any, Dict, List, Optional, Union

import httpx
from fastapi import FastAPI, Request, Response, Header

# ----------------------- Config -----------------------
API_BASE = "https://api.agromonitoring.com/agro/1.0"
POLYGON_FILE = os.getenv("POLYGON_JSON_PATH", "polygon.json")
app = FastAPI(title="Agro NDVI (last 30 days)", version="0.1.0")

# ----------------------- Helpers -----------------------

def filter_clear_scenes(ndvi_list, cloud_limit: float = 80.0):
    """
    Filters NDVI results to remove scenes with excessive cloud cover.
    :param ndvi_list: List of NDVI scene dictionaries from AgroMonitoring.
    :param cloud_limit: Max cloud % allowed (default 80%).
    :return: Filtered list of clear-sky scenes.
    """
    if not isinstance(ndvi_list, list):
        return []
    return [scene for scene in ndvi_list if scene.get("cl", 100) < cloud_limit]


def parse_time(value: Union[int, str]) -> int:
    """Accepts unix seconds or ISO date (YYYY-MM-DD or full ISO) and returns unix seconds."""
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit():
            return int(s)
        # Try ISO parsing
        from datetime import datetime
        for fmt in (None, "%Y-%m-%d"):
            try:
                if fmt:
                    dt = datetime.strptime(s, fmt)
                else:
                    dt = datetime.fromisoformat(s)
                return int(dt.timestamp())
            except Exception:
                pass
    raise ValueError("start/end must be unix seconds or ISO date string")

def unix_now() -> int:
    return int(time.time())

def last_15d() -> tuple[int, int]:
    end = unix_now()
    start = end - 15 * 24 * 3600
    return start, end

def load_center_from_file(polygon_id: str) -> Optional[Dict[str, float]]:
    """
    Reads polygon.json to find center for validation/use.
    NDVI doesn't need lat/lon, but we return it for completeness.
    """
    if not os.path.exists(POLYGON_FILE):
        return None
    try:
        with open(POLYGON_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None

    polys = data.get("polygons", [])
    for p in polys:
        if p.get("id") == polygon_id:
            c = p.get("center")
            if isinstance(c, dict) and "lat" in c and "lon" in c:
                return {"lat": float(c["lat"]), "lon": float(c["lon"])}
            # quick fallback: try average of coordinates
            try:
                coords = p["geo_json"]["geometry"]["coordinates"][0]
                lons = [xy[0] for xy in coords]
                lats = [xy[1] for xy in coords]
                return {"lat": sum(lats)/len(lats), "lon": sum(lons)/len(lons)}
            except Exception:
                return None
    return None

async def get_json(url: str, params: Dict[str, Any]) -> Any:
    async with httpx.AsyncClient(timeout=25) as client:
        r = await client.get(url, params=params)
        if r.status_code == 200:
            try:
                return r.json()
            except json.JSONDecodeError:
                return {"_error": "Non-JSON response", "_status": r.status_code, "_text": r.text}
        else:
            try:
                details = r.json()
            except json.JSONDecodeError:
                details = {"message": r.text}
            return {"_error": "Request failed", "_status": r.status_code, "details": details}

# ----------------------- Simple HTTP test route -----------------------
@app.get("/ndvi30d")
async def ndvi_last_30_days_http(polygon_id: str):
    """
    Quick test via browser/curl:
      GET /ndvi30d?polygon_id=YOUR_ID
    Returns:
      {
        "polygon_id": "...",
        "center": {"lat": ..., "lon": ...} | null,
        "window": {"start": ..., "end": ...},
        "ndvi_history": [ ...raw NDVI items... ]
      }
    """
    api_key = os.getenv("AGROMONITORING_API_KEY")
    if not api_key:
        return {"error": "Set AGROMONITORING_API_KEY env var"}

    start, end = last_15d()
    center = load_center_from_file(polygon_id)  # optional; NDVI uses only polyid

    ndvi = await get_json(
        f"{API_BASE}/ndvi/history",
        {"polyid": polygon_id, "start": start, "end": end, "appid": api_key}
    )

    return {
        "polygon_id": polygon_id,
        "center": center,
        "window": {"start": start, "end": end},
        "ndvi_history": ndvi
    }

# ----------------------- Minimal MCP (one tool) -----------------------
SESSION_ID: Optional[str] = None

def jsonrpc_result(id_value: Optional[Union[int, str]], result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "result": result, "id": id_value}

def jsonrpc_error(id_value: Optional[Union[int, str]], code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "error": {"code": code, "message": message}, "id": id_value}

@app.post("/mcp")
async def mcp(
    request: Request,
    response: Response,
    mcp_session_id: Optional[str] = Header(default=None, alias="Mcp-Session-Id")
):
    global SESSION_ID
    try:
        body = await request.json()
    except Exception as e:
        return jsonrpc_error(None, -32700, f"Parse error: {e}")

    is_batch = isinstance(body, list)
    messages: List[Dict[str, Any]] = body if is_batch else [body]
    results: List[Dict[str, Any]] = []

    for msg in messages:
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        if method == "initialize":
            SESSION_ID = os.urandom(8).hex()
            response.headers["mcp-session-id"] = SESSION_ID
            results.append(jsonrpc_result(mid, {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agro-ndvi-30d", "version": "0.1.0"},
            }))
            continue

        if not SESSION_ID or mcp_session_id != SESSION_ID:
            results.append(jsonrpc_error(mid, -32001, "Session not initialized/invalid"))
            continue

        if method == "tools/list":
            results.append(jsonrpc_result(mid, {
                "tools": [
                    {
                        "name": "agro-ndvi-30d",
                        "description": "Returns NDVI history for the last 15 days for a polygon id. Also includes polygon center if found in polygon.json.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "polygon_id": {"type": "string", "description": "AgroMonitoring polygon id"}
                            },
                            "required": ["polygon_id"]
                        }
                    },
                    {
                        "name": "get-ndvi-history",
                        "description": "Fetch NDVI history for a polygon id between start and end. Optionally filter clear scenes by cloud percent.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "polygon_id": {"type": "string"},
                                "start": {"anyOf": [{"type": "integer"}, {"type": "string"}], "description": "unix seconds or ISO date"},
                                "end": {"anyOf": [{"type": "integer"}, {"type": "string"}], "description": "unix seconds or ISO date"},
                                "maxCloudPercent": {"type": "number", "default": 20, "description": "Keep scenes with cl < this percent"}
                            },
                            "required": ["polygon_id", "start", "end"]
                        }
                    }
                ]
            }))
            continue

        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "agro-ndvi-30d":
                polygon_id = args.get("polygon_id")
                if not polygon_id:
                    results.append(jsonrpc_error(mid, -32602, "polygon_id required"))
                    continue

                api_key = os.getenv("AGROMONITORING_API_KEY")
                if not api_key:
                    results.append(jsonrpc_result(mid, {"content": [{"type": "text", "text": "Set AGROMONITORING_API_KEY"}]}))
                    continue

                start, end = last_15d()
                center = load_center_from_file(polygon_id)

                ndvi = await get_json(
                    f"{API_BASE}/ndvi/history",
                    {"polyid": polygon_id, "start": start, "end": end, "appid": api_key}
                )

                payload = {
                    "polygon_id": polygon_id,
                    "center": center,
                    "window": {"start": start, "end": end},
                    "ndvi_history": ndvi,
                    "clear_scenes": filter_clear_scenes(ndvi, 20.0) if isinstance(ndvi, list) else []
                }

                results.append(jsonrpc_result(mid, {"content": [{"type": "json", "json": payload}]}))
                continue

            elif name == "get-ndvi-history":
                polygon_id = args.get("polygon_id")
                if not polygon_id:
                    results.append(jsonrpc_error(mid, -32602, "polygon_id required"))
                    continue
                try:
                    start = parse_time(args.get("start"))
                    end = parse_time(args.get("end"))
                except Exception as e:
                    results.append(jsonrpc_error(mid, -32602, f"Invalid time: {e}"))
                    continue
                max_cloud = args.get("maxCloudPercent", 20)
                try:
                    cloud_limit = float(max_cloud)
                except Exception:
                    cloud_limit = 20.0

                api_key = os.getenv("AGROMONITORING_API_KEY")
                if not api_key:
                    results.append(jsonrpc_result(mid, {"content": [{"type": "text", "text": "Set AGROMONITORING_API_KEY"}]}))
                    continue

                ndvi = await get_json(
                    f"{API_BASE}/ndvi/history",
                    {"polyid": polygon_id, "start": start, "end": end, "appid": api_key}
                )

                if isinstance(ndvi, dict) and ndvi.get("_error"):
                    # propagate upstream error in structured form
                    payload = {"polygon_id": polygon_id, "window": {"start": start, "end": end}, "error": ndvi}
                    results.append(jsonrpc_result(mid, {"content": [{"type": "json", "json": payload}]}))
                    continue

                clear_items = filter_clear_scenes(ndvi, cloud_limit)
                payload = {
                    "polygon_id": polygon_id,
                    "window": {"start": start, "end": end},
                    "all_scenes_count": len(ndvi) if isinstance(ndvi, list) else 0,
                    "clear_scenes_count": len(clear_items),
                    "clear_scenes": clear_items,
                    "all_scenes": ndvi,
                }
                results.append(jsonrpc_result(mid, {"content": [{"type": "json", "json": payload}]}))
                continue

            else:
                results.append(jsonrpc_error(mid, -32601, "Tool not found"))
                continue

        results.append(jsonrpc_error(mid, -32601, "Method not found"))

    return results if is_batch else results[0]
