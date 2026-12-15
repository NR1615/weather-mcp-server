"""Weather MCP server: exposes US National Weather Service alerts as MCP tools."""

import hmac
import logging
import os
import re
from typing import Any

import httpx2
import uvicorn
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

# Logs go to stderr, so they never mix with the MCP messages on stdout.
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

NWS_API_BASE = "https://api.weather.gov"
USER_AGENT = "mcp-weather-server/1.0"
REQUEST_TIMEOUT_SECONDS = 30.0

mcp = MCPServer("weather-server")


async def make_nws_request(url: str) -> Any:
    """GET a National Weather Service URL; return its JSON, or None on failure."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/geo+json"}
    async with httpx2.AsyncClient(
        follow_redirects=True, timeout=REQUEST_TIMEOUT_SECONDS
    ) as client:
        try:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception:
            logger.exception("NWS request failed: %s", url)
            return None


def format_alert(feature: dict) -> str:
    """Format one NWS alert feature as readable text."""
    props = feature["properties"]
    return (
        f"Event: {props.get('event', 'Unknown')}\n"
        f"Area: {props.get('areaDesc', 'Unknown')}\n"
        f"Severity: {props.get('severity', 'Unknown')}\n"
        f"Description: {props.get('description', 'No description available')}\n"
        f"Instruction: {props.get('instruction', 'No instruction available')}"
    )


@mcp.tool()
async def get_alerts(state: str) -> str:
    """Get active weather alerts for a US state.

    Args:
        state: Two-letter US state code (e.g. CA, NY).
    """
    state = state.strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", state):
        raise ToolError("state must be a two-letter US state code, e.g. CA or NY")

    data = await make_nws_request(f"{NWS_API_BASE}/alerts/active/area/{state}")

    if not data or "features" not in data:
        raise ToolError("Unable to fetch alerts")
    if not data["features"]:
        return f"No active alerts for {state}."

    return "\n---\n".join(format_alert(feature) for feature in data["features"])


@mcp.tool()
async def get_active_alerts_count() -> dict:
    """Get the total number of active weather alerts across the US."""
    data = await make_nws_request(f"{NWS_API_BASE}/alerts/active/count")

    if not data or "total" not in data:
        raise ToolError("Unable to fetch active alerts count")

    return {"total_active_alerts": data["total"]}


@mcp.tool()
async def get_forecast(latitude: float, longitude: float) -> str:
    """Get the weather forecast for a US location.
    Args:
    latitude: Latitude of the location (e.g. 37.77 for San Francisco).
    longitude: Longitude of the location (e.g. -122.42 for San Francisco).
    """
    points = await make_nws_request(f"{NWS_API_BASE}/points/{latitude},{longitude}")
    if not points or "properties" not in points:
        raise ToolError("Unable to fetch forecast")

    forecast_url = points["properties"].get("forecast")
    if not forecast_url:
        raise ToolError("Unable to fetch forecast URL")

    forecast_data = await make_nws_request(forecast_url)
    if not forecast_data or "properties" not in forecast_data:
        raise ToolError("Unable to fetch forecast")

    required_data = forecast_data["properties"].get("periods", [])[:5]
    if not required_data:
        raise ToolError("Unable to fetch forecast periods")

    return "\n---\n".join(
        f"Period: {period.get('name', 'Unknown')}\n"
        f"Temperature: {period.get('temperature', 'Unknown')}\n"
        f"Wind Speed: {period.get('windSpeed', 'Unknown')}\n"
        f"Temperature Unit: {period.get('temperatureUnit', 'Unknown')}\n"
        f"Weather: {period.get('shortForecast', 'Unknown')}"
        for period in required_data
    )


@mcp.resource("weather://alerts/{state}")
async def alerts_resource(state: str) -> str:
    """Active weather alerts for a US state."""
    return await get_alerts(state)


@mcp.prompt()
def weather_briefing(state: str) -> str:
    """A friendly daily weather briefing for a US state."""
    return (
        f"Give me a short, friendly weather briefing for the US state {state}. "
        f"First, use get_alerts to check the active weather alerts in {state}. "
        f"Then find the largest city in {state} and use get_forecast with that "
        "city's latitude and longitude. "
        "Summarize the alerts and the forecast in a few sentences. "
        "If there are severe alerts, mention them first."
    )


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> JSONResponse:
    """Health check for load balancers: always 200 while the server is running."""
    return JSONResponse({"status": "ok"})


class ApiKeyMiddleware:
    """Let a request in only if it carries the right API key.

    Clients send the key in a header: ``Authorization: Bearer <key>``.
    The health check stays public so the load balancer can reach it.
    """

    def __init__(self, app, api_key: str, public_paths=frozenset({"/health"})):
        self.app = app
        self.expected = f"Bearer {api_key}".encode()
        self.public_paths = public_paths

    async def __call__(self, scope, receive, send):
        # Only check web requests; let startup/shutdown events and public paths through.
        if scope["type"] != "http" or scope["path"] in self.public_paths:
            await self.app(scope, receive, send)
            return

        provided = dict(scope["headers"]).get(b"authorization", b"")
        # compare_digest takes the same time whether the key is right or wrong,
        # so attackers can't guess the key one character at a time.
        if hmac.compare_digest(provided, self.expected):
            await self.app(scope, receive, send)
            return

        response = JSONResponse(
            {"error": "unauthorized"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
        await response(scope, receive, send)


def build_http_app(api_key: str, host: str):
    """The MCP HTTP app, wrapped so every request except /health needs the key."""
    return ApiKeyMiddleware(mcp.streamable_http_app(host=host), api_key)


def main() -> None:
    """Run the server (the entry point for the `mcp-server` command).

    Configured with environment variables, so the same code and image work
    everywhere:

        MCP_TRANSPORT  "stdio" (default) or "streamable-http"
        HOST           address to listen on for HTTP (default 127.0.0.1;
                       use 0.0.0.0 inside a container)
        PORT           port to listen on for HTTP (default 8000)
        MCP_API_KEY    secret key clients must send as "Authorization: Bearer <key>"
                       (required for HTTP)
    """
    transport = os.environ.get("MCP_TRANSPORT", "stdio")

    if transport == "stdio":
        logger.info("Starting weather server over stdio...")
        mcp.run(transport="stdio")

    elif transport == "streamable-http":
        host = os.environ.get("HOST", "127.0.0.1")
        port_text = os.environ.get("PORT", "8000")
        if not port_text.isdigit():
            raise SystemExit(f"PORT must be a number, got {port_text!r}")
        port = int(port_text)

        # Fail closed: never serve HTTP without a key.
        api_key = os.environ.get("MCP_API_KEY", "")
        if not api_key:
            raise SystemExit(
                "MCP_API_KEY must be set when MCP_TRANSPORT=streamable-http"
            )

        logger.info("Starting weather server on http://%s:%d/mcp", host, port)
        uvicorn.run(build_http_app(api_key, host), host=host, port=port)

    else:
        raise SystemExit(
            f"Unknown MCP_TRANSPORT {transport!r}: use 'stdio' or 'streamable-http'"
        )


if __name__ == "__main__":
    main()
