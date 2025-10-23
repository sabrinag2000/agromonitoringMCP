import os
import uuid
import json
from typing import Any, Dict, List, Optional, Union

import httpx
from fastapi import FastAPI, Header, Request, Response


app = FastAPI(title="Python FastAPI MCP Server", version="1.0.0")

# In-memory single-session store (minimal)
SESSION_ID: Optional[str] = None


def jsonrpc_error(id_value: Optional[Union[int, str]], code: int, message: str, data: Optional[Any] = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"jsonrpc": "2.0", "error": {"code": code, "message": message}, "id": id_value}
    if data is not None:
        err["error"]["data"] = data
    return err


def jsonrpc_result(id_value: Optional[Union[int, str]], result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "result": result, "id": id_value}


@app.get("/")
async def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/mcp")
async def mcp_endpoint(
    request: Request,
    response: Response,
    mcp_session_id: Optional[str] = Header(default=None, alias="Mcp-Session-Id"),
    mcp_protocol_version: Optional[str] = Header(default=None, alias="Mcp-Protocol-Version"),
):
    global SESSION_ID

    try:
        body = await request.json()
    except Exception as e:  # malformed JSON
        return jsonrpc_error(None, -32700, "Parse error", str(e))

    # Support both single and batch requests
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

        if method == "initialize":
            # Create new session each initialize
            SESSION_ID = uuid.uuid4().hex
            response.headers["mcp-session-id"] = SESSION_ID

            # Minimal initialize result
            init_result = {
                "protocolVersion": "2025-03-26",
                "capabilities": {
                    # Advertise tools support minimally
                    "tools": {}
                },
                "serverInfo": {"name": "python-fastapi-mcp", "version": "1.0.0"},
            }
            results.append(jsonrpc_result(msg_id, init_result))
            continue

        # For non-initialize calls, require session
        if not SESSION_ID:
            results.append(jsonrpc_error(msg_id, -32000, "Server not initialized"))
            continue
        if mcp_session_id is None or mcp_session_id != SESSION_ID:
            results.append(jsonrpc_error(msg_id, -32001, "Session not found or invalid"))
            continue

        # Protocol version is required after init (be lenient if missing)
        # You can enforce strictly by uncommenting the check below
        # if not mcp_protocol_version:
        #     results.append(jsonrpc_error(msg_id, -32000, "Mcp-Protocol-Version header is required"))
        #     continue

        if method == "tools/list":
            tools_payload = {
                "tools": [
                    {
                        "name": "get-weather",
                        "description": "Tool to get the weather for a city",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "city": {"type": "string", "description": "The name of the city"}
                            },
                            "required": ["city"],
                        },
                    }
                ]
            }
            results.append(jsonrpc_result(msg_id, tools_payload))
            continue

        if method == "tools/call":
            name: str = params.get("name")
            arguments: Dict[str, Any] = params.get("arguments", {}) or {}
            if name != "get-weather":
                results.append(jsonrpc_error(msg_id, -32601, "Tool not found"))
                continue

            city = arguments.get("city")
            if not isinstance(city, str) or not city:
                results.append(jsonrpc_error(msg_id, -32602, "Invalid params: 'city' required"))
                continue

            # Fetch geocoding and weather data via OpenWeather
            try:
                api_key = os.getenv("OPENWEATHER_API_KEY")
                if not api_key:
                    results.append(
                        jsonrpc_result(
                            msg_id,
                            {
                                "content": [
                                    {
                                        "type": "text",
                                        "text": "OpenWeather API key missing. Set OPENWEATHER_API_KEY environment variable.",
                                    }
                                ]
                            },
                        )
                    )
                    continue

                async with httpx.AsyncClient(timeout=20) as client:
                    geo_resp = await client.get(
                        "https://api.openweathermap.org/geo/1.0/direct",
                        params={"q": city, "limit": 1, "appid": api_key},
                    )
                    if geo_resp.status_code != 200:
                        detail = geo_resp.text
                        results.append(
                            jsonrpc_result(
                                msg_id,
                                {
                                    "content": [
                                        {
                                            "type": "text",
                                            "text": f"Geocoding request failed: {geo_resp.status_code} {detail}",
                                        }
                                    ]
                                },
                            )
                        )
                        continue

                    geo = geo_resp.json()
                    if not isinstance(geo, list) or len(geo) == 0:
                        results.append(
                            jsonrpc_result(
                                msg_id,
                                {"content": [{"type": "text", "text": f"City {city} not found."}]},
                            )
                        )
                        continue

                    lat = geo[0].get("lat")
                    lon = geo[0].get("lon")
                    if lat is None or lon is None:
                        results.append(
                            jsonrpc_result(
                                msg_id,
                                {
                                    "content": [
                                        {"type": "text", "text": f"Geocoding response missing coordinates for {city}."}
                                    ]
                                },
                            )
                        )
                        continue

                    weather_resp = await client.get(
                        "https://api.openweathermap.org/data/2.5/weather",
                        params={
                            "lat": lat,
                            "lon": lon,
                            "appid": api_key,
                            "units": "metric",
                        },
                    )
                    if weather_resp.status_code != 200:
                        try:
                            err_payload = weather_resp.json()
                            err_msg = err_payload.get("message", "")
                        except json.JSONDecodeError:
                            err_msg = weather_resp.text

                        results.append(
                            jsonrpc_result(
                                msg_id,
                                {
                                    "content": [
                                        {
                                            "type": "text",
                                            "text": f"Weather request failed: {weather_resp.status_code} {err_msg}",
                                        }
                                    ]
                                },
                            )
                        )
                        continue

                    weather = weather_resp.json()
                    results.append(
                        jsonrpc_result(
                            msg_id,
                            {"content": [{"type": "text", "text": json.dumps(weather, indent=2)}]},
                        )
                    )
            except Exception as e:
                results.append(
                    jsonrpc_result(
                        msg_id,
                        {"content": [{"type": "text", "text": f"Error fetching weather: {str(e)}"}]},
                    )
                )
            continue

        # Unknown method
        results.append(jsonrpc_error(msg_id, -32601, "Method not found"))

    # Batch vs single response
    if is_batch:
        return results
    else:
        return results[0]
