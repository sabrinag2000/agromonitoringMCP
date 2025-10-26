# app.py
import os
import json
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

import httpx
from fastapi import FastAPI, Header, Request, Response, Query
from fastapi.middleware.cors import CORSMiddleware

API_BASE = "https://api.agromonitoring.com/agro/1.0"

app = FastAPI(title="AgroMonitoring NDVI MCP Server", version="1.0.0")

# CORS so Agent Builder / frontends can call directly if needed
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,
)

# -------------------- Helpers --------------------
def to_unix(value: Union[str, int, float]) -> int:
    """
    Accepts UNIX seconds (int/float/str) or ISO-8601/`YYYY-MM-DD` strings,
    returns UNIX seconds (int).
    """
    if isinstance(value, (int, float)):
        return int(value)

    s = str(value).strip()
    # Try UNIX in string
    if s.isdigit():
        return int(s)

    # Try common ISO formats
    for fmt in (
        "%Y-%m-%d",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            return int(dt.timestamp())
        except ValueError:
            pass

    # Last-resort: fromisoformat (Python 3.11+ tolerates more forms)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return int(dt.timestamp())
    except Exception:
        raise ValueError(f"Could not parse date/time: {value!r}. "
                         f"Use UNIX seconds or ISO date like 2025-10-26.")

async def get_json(url: str, params: Dict[str, Any]) -> Any:
    async with httpx.AsyncClient(timeout=30) as client:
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

# -------------------- Simple HTTP (for quick tests) --------------------
@app.get("/")
async def health():
    return {"status": "ok"}

@app.get("/ndvi")
async def ndvi_http(
    polygon_id: str = Query(..., description="AgroMonitoring polygon id"),
    start: str = Query(..., description="Start (UNIX seconds or ISO date, e.g. 2025-10-01)"),
    end: str = Query(..., description="End (UNIX seconds or ISO date, e.g. 2025-10-15)"),
):
    """
    Example:
      GET /ndvi?polygon_id=6889...cca8&start=2025-10-01&end=2025-10-15
      GET /ndvi?polygon_id=...&start=1730169600&end=1731638400
    """
    api_key = os.getenv("AGROMONITORING_API_KEY")
    if not api_key:
        return {"error": "Set AGROMONITORING_API_KEY environment variable on Render."}

    try:
        start_unix = to_unix(start)
        end_unix = to_unix(end)
    except ValueError as e:
        return {"error": str(e)}

    payload = await get_json(
        f"{API_BASE}/ndvi/history",
        {"polyid": polygon_id, "start": start_unix, "end": end_unix, "appid": api_key},
    )
    return {
        "polygon_id": polygon_id,
        "window": {"start": start_unix, "end": end_unix},
        "ndvi_history": payload,
    }

# -------------------- Minimal MCP JSON-RPC --------------------
SESSION_ID: Optional[str] = None

def jsonrpc_error(id_value: Optional[Union[int, str]], code: int, message: str, data: Optional[Any] = None):
    err = {"jsonrpc": "2.0", "error": {"code": code, "message": message}, "id": id_value}
    if data is not None:
        err["error"]["data"] = data
    return err

def jsonrpc_result(id_value: Optional[Union[int, str]], result: Any):
    return {"jsonrpc": "2.0", "result": result, "id": id_value}

@app.get("/mcp")
async def mcp_hint():
    return {"message": "Use POST /mcp with JSON-RPC (initialize, tools/list, tools/call)."}

@app.post("/mcp")
async def mcp(
    request: Request,
    response: Response,
    mcp_session_id: Optional[str] = Header(default=None, alias="Mcp-Session-Id"),
):
    """
    Tools:
      - agro-ndvi:
          arguments: { polygon_id: string, start: string|number, end: string|number }
          returns: JSON string of NDVI history with the requested time window
    """
    global SESSION_ID

    try:
        body = await request.json()
    except Exception as e:
        return jsonrpc_error(None, -32700, "Parse error", str(e))

    is_batch = isinstance(body, list)
    messages: List[Dict[str, Any]] = body if is_batch else [body]
    results: List[Dict[str, Any]] = []

    for msg in messages:
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params", {}) or {}

        if method == "initialize":
            SESSION_ID = os.urandom(8).hex()
            response.headers["mcp-session-id"] = SESSION_ID
            init_result = {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agro-ndvi-mcp", "version": "1.0.0"},
            }
            results.append(jsonrpc_result(msg_id, init_result))
            continue

        if not SESSION_ID or mcp_session_id != SESSION_ID:
            results.append(jsonrpc_error(msg_id, -32001, "Session not initialized/invalid"))
            continue

        if method == "tools/list":
            tools_payload = {
                "tools": [
                    {
                        "name": "agro-ndvi",
                        "description": "Fetch NDVI history for a polygon id and time window (start/end).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "polygon_id": {"type": "string", "description": "AgroMonitoring polygon id"},
                                "start": {"type": ["string", "number"], "description": "Start (UNIX seconds or ISO date)"},
                                "end": {"type": ["string", "number"], "description": "End (UNIX seconds or ISO date)"}
                            },
                            "required": ["polygon_id", "start", "end"]
                        }
                    }
                ]
            }
            results.append(jsonrpc_result(msg_id, tools_payload))
            continue

        if method == "tools/call":
            name: str = params.get("name")
            args: Dict[str, Any] = params.get("arguments", {}) or {}

            if name != "agro-ndvi":
                results.append(jsonrpc_error(msg_id, -32601, "Tool not found"))
                continue

            api_key = os.getenv("AGROMONITORING_API_KEY")
            if not api_key:
                results.append(jsonrpc_result(msg_id, {"content": [{"type": "text", "text": "Set AGROMONITORING_API_KEY"}]}))
                continue

            polygon_id = args.get("polygon_id")
            start = args.get("start")
            end = args.get("end")

            if not polygon_id or start is None or end is None:
                results.append(jsonrpc_error(msg_id, -32602, "Required: polygon_id, start, end"))
                continue

            try:
                start_unix = to_unix(start)
                end_unix = to_unix(end)
            except ValueError as e:
                results.append(jsonrpc_error(msg_id, -32602, str(e)))
                continue

            data = await get_json(
                f"{API_BASE}/ndvi/history",
                {"polyid": polygon_id, "start": start_unix, "end": end_unix, "appid": api_key},
            )

            payload = {
                "polygon_id": polygon_id,
                "window": {"start": start_unix, "end": end_unix},
                "ndvi_history": data
            }

            # Return as MCP content (JSON string so most agents can parse easily)
            results.append(jsonrpc_result(msg_id, {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}))
            continue

        results.append(jsonrpc_error(msg_id, -32601, "Method not found"))

    return results if is_batch else results[0]
