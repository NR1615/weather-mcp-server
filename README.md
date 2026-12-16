# Weather MCP Server

[![CI](https://github.com/NR1615/weather-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/NR1615/weather-mcp-server/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server that gives AI assistants live US weather alerts and forecasts from the [National Weather Service](https://www.weather.gov/documentation/services-web-api).

- Runs **locally over stdio** for Claude Desktop and Claude Code, or as an **authenticated HTTP service**
- Ships as a small, multi-architecture, non-root **Docker image**, published by CI
- **Deployed on AWS ECS Fargate** behind an Application Load Balancer
- Includes a terminal **chat client** that connects a Groq-hosted LLM to any MCP server

Ask your assistant *"Are there any weather alerts in Texas, and what's the forecast for Austin?"*

## What the server offers

| Type | Name | What it does |
|---|---|---|
| Tool | `get_alerts(state)` | Every active alert for a two-letter US state code: event, area, severity, description and instructions |
| Tool | `get_forecast(latitude, longitude)` | The next five forecast periods for a US location: temperature, wind and conditions |
| Tool | `get_active_alerts_count()` | Total number of active alerts across the US |
| Resource | `weather://alerts/{state}` | Active alerts for a state as data a client can attach as context |
| Prompt | `weather_briefing(state)` | A ready-made request: check the alerts and the forecast for the largest city, then write a short briefing |

Expected failures, such as an invalid state code, a location outside the US or the NWS API being down, return a clear `ToolError` message to the AI instead of crashing.

## Architecture

### Local: stdio

```mermaid
flowchart LR
    U[You] --> C["MCP client<br/>Claude Desktop · Claude Code ·<br/>mcp-weather-client"]
    C -- "JSON-RPC over stdio<br/>(docker run -i)" --> S["weather-mcp<br/>container"]
    S -- HTTPS --> N[api.weather.gov]
    C -. "LLM calls<br/>(chat client only)" .-> G[Groq API]
```

The client starts the container and talks to it over stdin and stdout, so nothing listens on the network. Logs go to stderr, so they never mix with protocol messages.

### Cloud: AWS ECS Fargate

```mermaid
flowchart LR
    C["MCP client<br/>Claude Code · Inspector"]

    subgraph AWS["AWS · us-east-2 · default VPC · public subnets in 3 AZs"]
        ALB["Application Load Balancer<br/>internet-facing · listener HTTP:80<br/>SG: 80 from anywhere"]
        TG["Target group<br/>IP targets · port 8000<br/>health check GET /health"]
        T["ECS service → Fargate task<br/>0.25 vCPU · 512 MB<br/>SG: 8000 from the ALB SG only"]
        SM[("Secrets Manager<br/>API key")]
        CW[("CloudWatch Logs")]
    end

    GH[("ghcr.io<br/>container image")]
    NWS["api.weather.gov"]

    C -- "Authorization: Bearer key" --> ALB --> TG --> T
    GH -. "image pull at start" .-> T
    SM -. "MCP_API_KEY via valueFrom" .-> T
    T -. "logs" .-> CW
    T -- "HTTPS" --> NWS
```

The same image runs in HTTP mode. The task accepts traffic only from the load balancer's security group, gets its API key from Secrets Manager at startup, and runs with an execution role that can read only that one secret. ECS replaces the task automatically if `/health` stops answering. It runs a single task because MCP sessions live in memory.

## Quick start

Requires only [Docker](https://docs.docker.com/get-docker/). CI publishes an image for `linux/amd64` and `linux/arm64` on every push to `main`:

```bash
docker pull ghcr.io/nr1615/weather-mcp-server
```

### Use with Claude Code

```bash
claude mcp add weather -- docker run -i --rm ghcr.io/nr1615/weather-mcp-server
```

### Use with Claude Desktop

Add this to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "weather": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "ghcr.io/nr1615/weather-mcp-server"]
    }
  }
}
```

### Try it in the MCP Inspector

```bash
npx @modelcontextprotocol/inspector docker run -i --rm ghcr.io/nr1615/weather-mcp-server
```

### Build the image yourself

```bash
git clone https://github.com/NR1615/weather-mcp-server.git
cd weather-mcp-server
docker build -t weather-mcp .
```

Then use `weather-mcp` in place of `ghcr.io/nr1615/weather-mcp-server`.

## Run over HTTP

Set `MCP_TRANSPORT=streamable-http` to run the server as a long-lived web service:

```bash
export MCP_KEY="$(openssl rand -hex 32)"
docker run --rm -p 8000:8000 \
  -e MCP_TRANSPORT=streamable-http \
  -e MCP_API_KEY="$MCP_KEY" \
  ghcr.io/nr1615/weather-mcp-server
```

The MCP endpoint is `http://localhost:8000/mcp`. Connect Claude Code to it with:

```bash
claude mcp add --transport http weather-http http://localhost:8000/mcp \
  --header "Authorization: Bearer $MCP_KEY"
```

| Variable | Default | Meaning |
|---|---|---|
| `MCP_TRANSPORT` | `stdio` | `stdio` or `streamable-http` |
| `MCP_API_KEY` | none | Shared secret that clients send as a bearer token. Required in HTTP mode |
| `HOST` | `127.0.0.1` locally, `0.0.0.0` in the image | Address to listen on (HTTP only) |
| `PORT` | `8000` | Port to listen on (HTTP only) |

| Endpoint | Auth | Purpose |
|---|---|---|
| `POST /mcp` | Bearer key | MCP messages. Requests without a valid key get `401 Unauthorized` |
| `GET /health` | Public | Returns `{"status": "ok"}` for load-balancer health checks |

## Security

| Area | How |
|---|---|
| Fail closed | In HTTP mode the server refuses to start without `MCP_API_KEY`, so it can never run open by accident |
| Key checks | Keys are compared in constant time (`hmac.compare_digest`) to resist timing attacks, and never logged |
| Secrets | No secret is in the code, the image or git. On AWS, ECS injects the key from Secrets Manager by reference |
| Least privilege | The container runs as a non-root user. The IAM execution role can read only its own secret. The task's security group accepts traffic only from the load balancer |

**Known limits:** the AWS endpoint uses plain HTTP, so the key is not encrypted in transit yet; HTTPS is next on the roadmap. One shared key suits a single owner. Per-user OAuth 2.1, which the MCP spec defines, is the step for multiple users.

## The Docker image

| Practice | How |
|---|---|
| Small image | Multi-stage build: `uv` and build tools stay in the builder stage, and only the virtual environment and source reach the final image (about 55 MB compressed) |
| Reproducible | Pinned base image (`python:3.13-slim`) and exact dependency versions from `uv.lock` (`uv sync --locked`) |
| Fast rebuilds | Dependencies are installed before the source is copied, so code changes reuse the cached dependency layer |
| Non-root | The server runs as an unprivileged `appuser` |
| No secrets | [`.dockerignore`](.dockerignore) excludes `.env`, `.git` and local build artifacts |
| No dev tools | `--no-dev` keeps pytest and ruff out of the runtime image |
| One image, two modes | stdio or HTTP is chosen at run time with environment variables |

## Local development

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                      # install dependencies, including dev tools
uv run mcp-server            # start the server on stdio
uv run pytest                # run the tests
uv run ruff format .         # format the code
uv run ruff check .          # lint the code
```

### Chat client

A terminal chat client connects an LLM (via [Groq](https://console.groq.com)) to any MCP server and runs the tool-calling loop:

```bash
cp .env.example .env                                         # then add your GROQ_API_KEY
uv run mcp-weather-client mcp-server                         # local server
uv run mcp-weather-client docker run -i --rm weather-mcp     # containerized server
```

## Testing and CI

The tests run offline: the NWS API is replaced with fakes, so results never depend on live weather. They cover every tool, the resource and the prompt, error handling, transport configuration, the health endpoint and API key checks.

Every push and pull request runs [GitHub Actions](.github/workflows/ci.yml):

1. **Lint and test:** ruff formatting and lint checks, then the test suite
2. **Docker smoke test:** build the image, confirm it runs as non-root, and send a real MCP `initialize` request over stdio and over HTTP (expecting `401` without the key and success with it)
3. **Publish** (on `main` only): build for `linux/amd64` and `linux/arm64` and push to `ghcr.io/nr1615/weather-mcp-server`, tagged `latest` and with the commit SHA

Each stage runs only if the previous one passed, so a broken image is never published.

## Project structure

```text
src/mcp_server/
    weather.py          MCP server: tools, resource, prompt, health check,
                        API key middleware (entry point: mcp-server)
    client.py           Groq-powered chat client (entry point: mcp-weather-client)
tests/                  Offline tests (the NWS API is faked)
Dockerfile              Multi-stage, non-root production image
.github/workflows/      CI: lint, tests, Docker smoke tests, image publishing
```

## License

[MIT](LICENSE)
