# FastAPI MCP Server (Python)

A minimal MCP-compatible server over HTTP using FastAPI. It handles JSON responses (no SSE streaming) and exposes a single tool `get-weather` similar to the Node server.

## Features
- Implements basic MCP JSON-RPC methods over HTTP:
  - `initialize`
  - `tools/list`
  - `tools/call`
- Stateless (single in-memory session) with `mcp-session-id` header on initialize.
- Weather tool uses Open‑Meteo APIs.

## Setup
```
cd python-fastapi-mcp
python -m venv .venv
. .venv/Scripts/activate   # Windows
# or: source .venv/bin/activate
pip install -r requirements.txt
```

## Run
```
uvicorn app:app --host 0.0.0.0 --port 8000
```

## Test (curl)
1) Initialize session
```
curl -i -X POST http://localhost:8000/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{
    "jsonrpc":"2.0",
    "id":1,
    "method":"initialize",
    "params":{
      "protocolVersion":"2025-03-26",
      "capabilities":{},
      "clientInfo":{"name":"curl","version":"0.1"}
    }
  }'
```
Copy the `mcp-session-id` header from the response.

2) List tools
```
curl -i -X POST http://localhost:8000/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Mcp-Session-Id: <SESSION_ID>" \
  -H "Mcp-Protocol-Version: 2025-03-26" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
```

3) Call tool
```
curl -i -X POST http://localhost:8000/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Mcp-Session-Id: <SESSION_ID>" \
  -H "Mcp-Protocol-Version: 2025-03-26" \
  -d '{
    "jsonrpc":"2.0",
    "id":3,
    "method":"tools/call",
    "params":{"name":"get-weather","arguments":{"city":"London"}}
  }'
```

## Notes
- This server returns JSON responses only (no SSE). That’s compatible with clients that support JSON responses in MCP Streamable HTTP.
- For production, consider persisting sessions or implementing more of the Streamable HTTP spec.
