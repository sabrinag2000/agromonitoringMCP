1. Run the Server Locally
▶️ Start a PowerShell terminal
cd "C:\path\to\your\project"

🧱 (Optional) Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

📦 Install dependencies
pip install fastapi "uvicorn[standard]" httpx

🏃 Run the server
uvicorn main:app --host 127.0.0.1 --port 8000 --reload


✅ Expected output:

INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)

🧩 2. Test the MCP Endpoint

Open a second PowerShell window to send requests.

🔹 Health Check
curl http://127.0.0.1:8000/


✅ Response:

{"status": "ok"}

🔹 Initialize Session

This creates a new MCP session and returns a session ID in the headers.

$initBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'
$resp = Invoke-WebRequest -Uri "http://127.0.0.1:8000/mcp" -Method POST -ContentType "application/json" -Body $initBody
$SID = $resp.Headers["mcp-session-id"]
$SID


✅ Example output:

8a4b1d92fa814fb2846f3a28efb2d2f3

🔹 List Tools
$headers = @{
  "Content-Type"        = "application/json"
  "Mcp-Session-Id"      = $SID
  "Mcp-Protocol-Version"= "2025-03-26"
}
$listBody = '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'
Invoke-WebRequest -Uri "http://127.0.0.1:8000/mcp" -Method POST -Headers $headers -Body $listBody | Select-Object -ExpandProperty Content


✅ Response:

{
  "jsonrpc": "2.0",
  "result": {
    "tools": [
      {
        "name": "get-weather",
        "description": "Tool to get the weather for a city"
      }
    ]
  },
  "id": 2
}

🔹 Call the Weather Tool
$callBody = '{"jsonrpc":"2.0","id":"3","method":"tools/call","params":{"name":"get-weather","arguments":{"city":"Calgary"}}}'
Invoke-WebRequest -Uri "http://127.0.0.1:8000/mcp" -Method POST -Headers $headers -Body $callBody | Select-Object -ExpandProperty Content


✅ Response includes live Open-Meteo JSON weather data for your city.

🧹 3. Stop the Server

Return to the PowerShell window running Uvicorn and press:

Ctrl + C

🛠 Notes

Make sure ports 8000 (or your chosen port) are free.

Always call initialize first — later requests must include:

Mcp-Session-Id header (from initialize)

Mcp-Protocol-Version: 2025-03-26

Works on Windows PowerShell, Windows Terminal, or any shell.