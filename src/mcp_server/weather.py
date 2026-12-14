"""Weather MCP server: exposes US National Weather Service alerts as MCP tools."""

import logging
import re
from typing import Any

import httpx2
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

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


def main() -> None:
    """Run the server over stdio (the entry point for the `mcp-server` command)."""
    logger.info("Starting weather server...")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
