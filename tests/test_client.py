"""Tests for the chat client's pure helper logic (no network, no LLM)."""

import sys

import pytest

from mcp_server.client import server_params


def test_python_script_runs_with_current_interpreter(tmp_path):
    script = tmp_path / "server.py"
    script.write_text("")

    params = server_params([str(script)])

    assert params.command == sys.executable
    assert params.args == [str(script)]


def test_js_script_runs_with_node(tmp_path):
    script = tmp_path / "server.js"
    script.write_text("")

    params = server_params([str(script)])

    assert params.command == "node"
    assert params.args == [str(script)]


def test_missing_script_raises():
    with pytest.raises(FileNotFoundError):
        server_params(["does_not_exist.py"])


def test_installed_command():
    params = server_params(["mcp-server"])

    assert params.command == "mcp-server"
    assert params.args == []


def test_docker_command_is_passed_through():
    params = server_params(["docker", "run", "-i", "--rm", "weather-mcp"])

    assert params.command == "docker"
    assert params.args == ["run", "-i", "--rm", "weather-mcp"]


def test_empty_command_raises():
    with pytest.raises(ValueError):
        server_params([])
