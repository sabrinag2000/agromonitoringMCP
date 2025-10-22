import 'dotenv/config';
import express from "express";
import { z } from "zod";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { fetch } from "undici";
import crypto from "node:crypto";



const server = new McpServer({
  name: "weather-mcp-server",
  version: "1.0.0",
});

// ---------- your tool, unchanged ----------
server.tool(
  "get-weather",
  "Tool to get the weather for a city",
  {
    city: z.string().describe("The name of the city to get the weather for"),
  },
  async ({ city }) => {
    // 1) geocode
    const resp = await fetch(
      `https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(city)}&count=10&language=en&format=json`
    );
    if (!resp.ok) {
      return {
        content: [{ type: "text", text: `Geocoding request failed: ${resp.status} ${resp.statusText}` }],
      };
    }
    const data = await resp.json() as { results?: Array<{ latitude: number; longitude: number }> };

    if (!data.results?.length) {
      return { content: [{ type: "text", text: `City ${city} not found.` }] };
    }

    // 2) weather by lat/lon
    const { latitude, longitude } = data.results[0];
    const weatherResponse = await fetch(
      `https://api.open-meteo.com/v1/forecast?latitude=${latitude}&longitude=${longitude}`
      + `&hourly=temperature_2m`
      + `&current=temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation,rain,showers,cloud_cover,apparent_temperature`
    );
    if (!weatherResponse.ok) {
      return {
        content: [{ type: "text", text: `Weather request failed: ${weatherResponse.status} ${weatherResponse.statusText}` }],
      };
    }
    const weatherData = await weatherResponse.json();

    return {
      content: [{ type: "text", text: JSON.stringify(weatherData, null, 2) }]
    };
  }
);




// ---------- HTTP transport ----------
const app = express();
app.use(express.json());

// simple bearer auth so you can add a header in Agent Builder
// app.use((req, res, next) => {
//   const required = process.env.MCP_BEARER_TOKEN;
//   if (!required) return next(); // auth disabled
//   const auth = req.headers.authorization || "";
//   if (auth === `Bearer ${required}`) return next();
//   res.status(401).json({ error: "Unauthorized" });
// });

// The MCP endpoint Agent Builder will call:
app.get("/health", (_req, res) => res.status(200).send("ok"));
app.post("/mcp", async (req, res) => {
  const transport = new StreamableHTTPServerTransport({ 
    enableJsonResponse: true,
    sessionIdGenerator: () => crypto.randomUUID()
  });
  try {
    await server.connect(transport);
    await transport.handleRequest(req, res, req.body);
  } finally {
    transport.close();
  }
});

const port = Number(process.env.PORT || 3000);
app.listen(port, () => {
  console.log(`MCP server on http://localhost:${port}/mcp`);
});
