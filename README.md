# Weather MCP Server

[![CI](https://github.com/NR1615/weather-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/NR1615/weather-mcp-server/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server that gives AI assistants live US weather alerts from the [National Weather Service](https://www.weather.gov/documentation/services-web-api). It ships as a small, non-root Docker image and includes a terminal chat client powered by a Groq-hosted LLM.

Plug it into Claude Desktop, Claude Code, or any MCP client, then ask *"Are there any weather alerts in California right now?"*

## Tools

| Tool | Input | Returns |
|---|---|---|
| `get_alerts` | `state`: two-letter US state code (e.g. `CA`) | Every active alert for that state: event, area, severity, description and instructions |
| `get_forecast` | `latitude`, `longitude` of a US location | The next five forecast periods: temperature, wind and conditions |

### Resources and prompts

| Type | Name | What it provides |
|---|---|---|
| Resource | `weather://alerts/{state}` | Active alerts for a state as readable data, which a client can attach as context |
| Prompt | `weather_briefing(state)` | A ready-made request that has the AI check alerts and the forecast, then write a short briefing |
| `get_active_alerts_count` | none | Total number of active alerts across the US |

## How it works

```mermaid
flowchart LR
    U[You] --> C[MCP client<br/>Claude Desktop / Claude Code /<br/>mcp-weather-client]
    C -- "JSON-RPC over stdio<br/>(docker run -i)" --> S[weather-mcp<br/>container]
    S -- HTTPS --> N[api.weather.gov]
    C -. "LLM calls<br/>(chat client only)" .-> G[Groq API]
```

The server uses the **stdio** transport: the client starts the container and talks to it over stdin/stdout, so the image exposes no network ports. Logs go to stderr so they never mix with protocol messages.

## Quick start (Docker)

Requires only [Docker](https://docs.docker.com/get-docker/). A prebuilt image for both `linux/amd64` and `linux/arm64` is published to GitHub Container Registry on every push to `main`:

```bash
docker pull ghcr.io/nr1615/weather-mcp-server
```

The examples below use the prebuilt image. To build it yourself instead, run the following and use `weather-mcp` in place of `ghcr.io/nr1615/weather-mcp-server`:

```bash
git clone https://github.com/NR1615/weather-mcp-server.git
cd weather-mcp-server
docker build -t weather-mcp .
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

### Run over HTTP

By default the server speaks MCP over stdio, so a client on the same machine starts it. Set `MCP_TRANSPORT=streamable-http` to run it as a long-lived web service that clients reach over the network:

```bash
docker run --rm -p 8000:8000 \
  -e MCP_TRANSPORT=streamable-http \
  -e MCP_API_KEY="$(openssl rand -hex 32)" \
  ghcr.io/nr1615/weather-mcp-server
```

The MCP endpoint is then `http://localhost:8000/mcp`. Clients must send `Authorization: Bearer <MCP_API_KEY>`; requests without it get `401 Unauthorized`. `GET /health` stays public for load-balancer health checks.

| Variable | Default | Meaning |
|---|---|---|
| `MCP_TRANSPORT` | `stdio` | `stdio` or `streamable-http` |
| `HOST` | `127.0.0.1` locally, `0.0.0.0` in the image | Address to listen on (HTTP only) |
| `PORT` | `8000` | Port to listen on (HTTP only) |
| `MCP_API_KEY` | none (required for HTTP) | Shared secret that clients send as a bearer token. The server refuses to start in HTTP mode without one |

> **Security note:** the API key is compared in constant time and never logged. It's a single shared secret, so treat it like a password, inject it from a secrets manager in production, and rotate it if it leaks. Per-user OAuth 2.1, which the MCP spec defines, is the next step for multi-tenant use.

### Try it in the MCP Inspector

```bash
npx @modelcontextprotocol/inspector docker run -i --rm ghcr.io/nr1615/weather-mcp-server
```

## Deployed on AWS ECS Fargate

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

## The Docker image

The [Dockerfile](Dockerfile) follows production practices:

| Practice | How |
|---|---|
| Small image | A multi-stage build: `uv` and build tooling stay in the builder stage, and only the virtual environment and source reach the final image (about 55 MB compressed) |
| Reproducible builds | Pinned base image (`python:3.13-slim`) and exact dependency versions from `uv.lock` (`uv sync --locked`) |
| Fast rebuilds | Dependencies are installed before source code is copied, so code changes reuse the cached dependency layer |
| Least privilege | The server runs as an unprivileged `appuser`, not root |
| No secrets in the image | [`.dockerignore`](.dockerignore) excludes `.env`, `.git` and local build artifacts |
| No dev tooling | `--no-dev` keeps pytest and ruff out of the runtime image |
| Configurable at run time | One image serves stdio or HTTP, chosen with environment variables; `HOST=0.0.0.0` and `EXPOSE 8000` are set for container networking |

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

The repo includes a terminal chat client that connects an LLM (via [Groq](https://console.groq.com)) to any MCP server:

```bash
cp .env.example .env         # then add your GROQ_API_KEY
uv run mcp-weather-client mcp-server                         # local server
uv run mcp-weather-client docker run -i --rm weather-mcp     # containerized server
```

## Project structure

```text
src/mcp_server/
    weather.py      MCP server and its tools (entry point: mcp-server)
    client.py       Groq-powered chat client (entry point: mcp-weather-client)
tests/              Offline tests (the NWS API is faked)
Dockerfile          Multi-stage, non-root production image
.github/workflows/  CI: lint, tests, Docker build and smoke test
```

## Continuous integration

Every push and pull request runs [GitHub Actions](.github/workflows/ci.yml) that:

1. Check formatting and lint with ruff.
2. Run the test suite.
3. Build the Docker image, confirm it runs as a non-root user, and send it a real MCP `initialize` request over both stdio and HTTP.
4. On `main` only: build for `linux/amd64` and `linux/arm64` and publish to `ghcr.io/nr1615/weather-mcp-server`, tagged `latest` and with the commit SHA.

## Roadmap

- [x] Publish a multi-architecture image (amd64 and arm64) to a container registry
- [x] Add a forecast tool using the NWS `/points` endpoint
- [x] Expose MCP resources and prompts
- [x] Add a Streamable HTTP transport option
- [x] Add API key authentication for the HTTP transport
- [x] Deploy the HTTP server to AWS ECS Fargate behind an Application Load Balancer
- [ ] Define the AWS infrastructure as code with AWS CDK
- [ ] Serve over HTTPS (Route 53 domain, ACM certificate, HTTPS listener)
- [ ] Push to private ECR from CI with GitHub OIDC, and deploy automatically
- [ ] Scale beyond one task (sticky sessions or stateless MCP mode)

## License

[MIT](LICENSE)
