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


FORECAST_URL = f"{weather.NWS_API_BASE}/gridpoints/MTR/85,105/forecast"

# Answer 1: the fake website says "the forecast is at this link"
POINTS_RESPONSE = {"properties": {"forecast": FORECAST_URL}}

# Answer 2: the fake website gives 7 forecast periods
FORECAST_RESPONSE = {
    "properties": {
        "periods": [
            {
                "name": f"Day {i}",
                "temperature": 60,
                "temperatureUnit": "F",
                "windSpeed": "10 mph",
                "shortForecast": "Sunny",
            }
            for i in range(1, 8)
        ]
    }
}


async def test_get_forecast(monkeypatch):
    calls = []

    # The fake actor that knows TWO lines
    async def fake_nws(url):
        calls.append(url)
        if "/points/" in url:
            return POINTS_RESPONSE  # question 1 gets the link
        return FORECAST_RESPONSE  # question 2 gets the forecast

    monkeypatch.setattr(weather, "make_nws_request", fake_nws)

    result = await weather.get_forecast(37.77, -122.42)

    assert "Period: Day 1" in result
    assert "Temperature: 60" in result
    assert "Weather: Sunny" in result
    assert result.count("Period:") == 5  # 7 periods given, only 5 shown
    assert calls == [f"{weather.NWS_API_BASE}/points/37.77,-122.42", FORECAST_URL]


async def test_get_forecast_outside_us(monkeypatch):
    # The fake website fails, like it does for Paris
    async def fake_nws(url):
        return None

    monkeypatch.setattr(weather, "make_nws_request", fake_nws)

    with pytest.raises(ToolError):
        await weather.get_forecast(48.85, 2.35)


async def test_alerts_resource_reuses_get_alerts(monkeypatch):
    # ARRANGE: the fake website has no alerts
    monkeypatch.setattr(weather, "make_nws_request", fake_nws({"features": []}))

    # ACT + ASSERT: the resource gives the same answer as get_alerts
    assert await weather.alerts_resource("NY") == "No active alerts for NY."


def test_weather_briefing_mentions_state_and_tools():
    # ACT: build the prompt text (no website call, so nothing to fake)
    text = weather.weather_briefing("TX")

    # ASSERT: it names the state and tells the AI which tools to use
    assert "TX" in text
    assert "get_alerts" in text
    assert "get_forecast" in text


@pytest.fixture
def fake_run(monkeypatch):
    """Replace mcp.run so main() records its arguments instead of starting."""
    calls = []
    monkeypatch.setattr(weather.mcp, "run", lambda **kwargs: calls.append(kwargs))
    for name in ("MCP_TRANSPORT", "HOST", "PORT"):
        monkeypatch.delenv(name, raising=False)
    return calls


def test_main_defaults_to_stdio(fake_run):
    weather.main()

    assert fake_run == [{"transport": "stdio"}]


def test_main_runs_http_with_host_and_port_from_env(fake_run, monkeypatch):
    monkeypatch.setenv("MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "9000")

    weather.main()

    assert fake_run == [
        {"transport": "streamable-http", "host": "0.0.0.0", "port": 9000}
    ]


def test_main_http_uses_safe_defaults(fake_run, monkeypatch):
    monkeypatch.setenv("MCP_TRANSPORT", "streamable-http")

    weather.main()

    assert fake_run == [
        {"transport": "streamable-http", "host": "127.0.0.1", "port": 8000}
    ]


@pytest.mark.parametrize(
    ("name", "value"), [("MCP_TRANSPORT", "carrier-pigeon"), ("PORT", "abc")]
)
def test_main_rejects_bad_settings(fake_run, monkeypatch, name, value):
    monkeypatch.setenv("MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv(name, value)

    with pytest.raises(SystemExit):
        weather.main()
    assert fake_run == []
