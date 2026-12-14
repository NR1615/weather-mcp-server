"""Tests for the weather MCP server tools.

The NWS API is replaced with a fake, so these tests run offline and are
deterministic.
"""

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server import weather

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def fake_nws(response, calls=None):
    """Build a stand-in for make_nws_request that returns a canned response."""

    async def _fake(url):
        if calls is not None:
            calls.append(url)
        return response

    return _fake


ALERT = {
    "properties": {
        "event": "Flood Warning",
        "areaDesc": "Sacramento County",
        "severity": "Severe",
        "description": "River expected to rise.",
        "instruction": "Move to higher ground.",
    }
}


def test_format_alert_includes_all_fields():
    text = weather.format_alert(ALERT)

    assert "Event: Flood Warning" in text
    assert "Area: Sacramento County" in text
    assert "Severity: Severe" in text
    assert "Description: River expected to rise." in text
    assert "Instruction: Move to higher ground." in text


def test_format_alert_uses_defaults_for_missing_fields():
    text = weather.format_alert({"properties": {}})

    assert "Event: Unknown" in text
    assert "No instruction available" in text


async def test_get_alerts_formats_each_alert(monkeypatch):
    calls = []
    monkeypatch.setattr(
        weather, "make_nws_request", fake_nws({"features": [ALERT, ALERT]}, calls)
    )

    result = await weather.get_alerts("ca")

    assert result.count("Event: Flood Warning") == 2
    assert "\n---\n" in result
    assert calls == [f"{weather.NWS_API_BASE}/alerts/active/area/CA"]


async def test_get_alerts_reports_no_alerts(monkeypatch):
    monkeypatch.setattr(weather, "make_nws_request", fake_nws({"features": []}))

    assert await weather.get_alerts("NY") == "No active alerts for NY."


@pytest.mark.parametrize("bad_state", ["", "C", "CAL", "12", "C1"])
async def test_get_alerts_rejects_invalid_state(monkeypatch, bad_state):
    calls = []
    monkeypatch.setattr(weather, "make_nws_request", fake_nws({}, calls))

    with pytest.raises(ToolError):
        await weather.get_alerts(bad_state)
    assert calls == [], "should not call the API with an invalid state"


@pytest.mark.parametrize("response", [None, {}, {"unexpected": True}])
async def test_get_alerts_raises_when_api_fails(monkeypatch, response):
    monkeypatch.setattr(weather, "make_nws_request", fake_nws(response))

    with pytest.raises(ToolError):
        await weather.get_alerts("CA")


async def test_get_active_alerts_count(monkeypatch):
    monkeypatch.setattr(weather, "make_nws_request", fake_nws({"total": 704}))

    assert await weather.get_active_alerts_count() == {"total_active_alerts": 704}


async def test_get_active_alerts_count_raises_when_api_fails(monkeypatch):
    monkeypatch.setattr(weather, "make_nws_request", fake_nws(None))

    with pytest.raises(ToolError):
        await weather.get_active_alerts_count()
