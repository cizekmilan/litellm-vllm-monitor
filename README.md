# LiteLLM vLLM Monitor

> Read-only monitoring dashboard for vLLM deployments behind LiteLLM.

## 🎯 Overview

LiteLLM vLLM Monitor is a standalone FastAPI service that discovers vLLM deployments from LiteLLM and polls their operational metrics directly from each vLLM instance.

It provides a compact web dashboard for comparing deployments in the same model group. The service is intentionally separate from LiteLLM request routing. It does not modify LiteLLM, intercept prompts, or make routing decisions.

The dashboard combines three read-only data sources:

1. LiteLLM provides deployment names, model groups, and API base URLs.
2. vLLM provides live health and Prometheus metrics for each deployment.
3. LiteLLM PostgreSQL spend logs provide historical prompt distribution when configured.

## 📸 Screenshots

![Dark live monitor](docs/screenshots/dashboard-live.gif)

Static light and dark PNG previews are available in `docs/screenshots/`.

## ✨ Features

- discovers deployment targets through LiteLLM `/model/info`
- derives vLLM endpoint URLs from each deployment `api_base`
- supports explicit target configuration when LiteLLM discovery is unavailable
- polls vLLM deployments asynchronously from one collector process
- displays active, queued, preempted, and completed request counters
- displays KV-cache occupancy with green, yellow, and red thresholds
- displays prefix cache hit rate calculated from counter deltas
- displays interval TTFT, trend, and the latest ten TTFT samples
- displays speculative decoding or MTP acceptance rate when available
- checks the vLLM `/health` endpoint and shows a health badge
- reads per-user context size from the vLLM `/v1/models` response
- groups and sorts deployments by model name and metrics URL
- shows prompt and prompt-token distribution for model groups with multiple deployments
- supports 1 hour through 7 day distribution periods
- provides Light, Dark, and System themes
- keeps provider and database credentials on the server side
- exposes read-only JSON endpoints for future routing or external dashboards

## 🧩 Architecture and data flow

```text
LiteLLM /model/info
        |
        v
  target discovery and normalization
        |
        +---------------------> vLLM /health
        +---------------------> vLLM /v1/models
        +---------------------> vLLM /metrics
        |
        v
  in-memory snapshots and short TTFT history
        |
        +---------------------> FastAPI /api/capacity
        |
        v
  browser dashboard

LiteLLM PostgreSQL LiteLLM_SpendLogs
        |
        v
  FastAPI /api/distribution
```

The collector refreshes deployment snapshots independently of browser requests. The browser refreshes the capacity view every two seconds and the distribution view every thirty seconds.

## 📊 Data sources and metric mapping

| Dashboard value | Source | Calculation or fallback |
| --- | --- | --- |
| Model and deployment | LiteLLM `/model/info` | Reads `model_name`, `model`, `api_base`, and deployment identifiers. |
| Active | vLLM `/metrics` | `vllm:num_requests_running` |
| Queued | vLLM `/metrics` | `vllm:num_requests_waiting`, with `vllm:num_requests_waiting_for_fsm` as an additional source. |
| Preempt | vLLM `/metrics` | `vllm:num_preemptions_total` |
| Total | vLLM `/metrics` | `vllm:request_success_total`, with `vllm:requests_successful_total` as a fallback. |
| KV cache | vLLM `/metrics` | `vllm:kv_cache_usage_perc`, with `vllm:gpu_cache_usage_perc` as a fallback. |
| Prefix hit | vLLM `/metrics` | Delta of `vllm:prefix_cache_hits_total` divided by delta of `vllm:prefix_cache_queries_total`. |
| TTFT | vLLM `/metrics` | Delta of `vllm:time_to_first_token_seconds_sum` divided by delta of `vllm:time_to_first_token_seconds_count`. |
| TTFT history | Collector memory | The latest ten interval TTFT samples per deployment. |
| MTP acceptance | vLLM `/metrics` | Delta of accepted speculative tokens divided by delta of draft tokens. |
| Context / user | vLLM `/v1/models` or `/models` | Reads `max_model_len`, `max_context_length`, or `context_length`. |
| Health | vLLM `/health` | HTTP success is healthy. Connection failures and non-success responses are unhealthy. |
| Prompt distribution | PostgreSQL `LiteLLM_SpendLogs` | Counts rows and sums `prompt_tokens` by normalized `api_base` and model group. |

TTFT, prefix hit rate, and MTP acceptance are interval values. They need a baseline and new counter samples. After a service restart, the first sample may be cumulative or unavailable until the next interval.

## 📦 Requirements

Runtime requirements:

- Python 3.10 or newer
- LiteLLM proxy with an accessible `/model/info` endpoint
- vLLM deployments exposing `/metrics`, `/health`, and an OpenAI-compatible `/v1/models` endpoint
- network access from the monitor process to LiteLLM, vLLM, and optionally PostgreSQL

Python dependencies are listed in `requirements.txt`:

- FastAPI
- Uvicorn
- HTTPX
- Psycopg with the binary PostgreSQL driver

PostgreSQL is optional. Without it, the capacity dashboard remains available and only the distribution view reports that its database is unavailable.

## 🔧 Configuration

Create a local environment file from the example:

```bash
cp .env.example .env
```

The `.env` file is ignored by Git and must never be committed.

### Core settings

```env
PLUGIN_HOST=127.0.0.1
PLUGIN_PORT=8090

LITELLM_PROXY_URL=http://127.0.0.1:4000
LITELLM_MASTER_KEY=replace-me

VLLM_API_KEY=replace-me
```

`LITELLM_MASTER_KEY` is used only for server-side LiteLLM discovery. `VLLM_API_KEY` is used as a shared bearer token for vLLM requests. Use the JSON token configuration when deployments require different credentials.

### Deployment discovery overrides

The normal path is LiteLLM discovery. Explicit configuration is available for deployments that cannot be discovered or whose metrics URL does not follow the default convention.

```env
VLLM_TARGETS_JSON=[{"model_name":"qwen","api_base":"http://vllm-a:8000"},{"model_name":"qwen","api_base":"http://vllm-b:8000"}]
VLLM_METRICS_URLS_JSON={"qwen-a":"http://vllm-a:8000/metrics","qwen-b":"http://vllm-b:8000/metrics"}
VLLM_METRICS_TOKENS_JSON={"qwen-a":"token-a","qwen-b":"token-b"}
```

`VLLM_METRICS_URLS_JSON` and `VLLM_METRICS_TOKENS_JSON` are keyed by the deployment identifier or another configured target key accepted by the collector.

### KV-cache capacity

vLLM reports KV-cache utilization as a percentage, but it does not expose the total token capacity in the same metric. The optional capacity setting can be supplied from the vLLM startup configuration or an external calculation:

```env
VLLM_KV_CACHE_TOKENS=1677722
```

For different deployment capacities, use `VLLM_KV_CACHE_TOKENS_JSON`. The legacy names `VLLM_TOTAL_CONTEXT_TOKENS` and `VLLM_TOTAL_CONTEXT_TOKENS_JSON` remain accepted as aliases.

### PostgreSQL distribution

When the monitor runs directly on the host and PostgreSQL is published on loopback, use:

```env
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5432
POSTGRES_DB=litellm
POSTGRES_USER=litellm
POSTGRES_PASSWORD=change-me
```

Alternatively, set `POSTGRES_DSN` or `DATABASE_URL`:

```env
POSTGRES_DSN=postgresql://user:password@host:5432/litellm
```

The distribution query is read-only and time-bounded. It reads `LiteLLM_SpendLogs`, normalizes `/v1` API suffixes, and returns only model groups that have more than one distinct deployment.

## 🚀 Running

The `_run.sh` helper creates a local virtual environment, installs `requirements.txt`, loads `.env`, and starts Uvicorn on port `8090` by default:

```bash
./_run.sh
```

Run Uvicorn directly when the environment is already prepared:

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

The service is designed to run as a separate process next to LiteLLM. It does not need to be added to the LiteLLM container and does not require a Dockerfile.

Check the service:

```bash
curl http://127.0.0.1:8090/health
curl http://127.0.0.1:8090/api/capacity
curl 'http://127.0.0.1:8090/api/distribution?hours=24&model_group=qwen'
```

## 🔌 HTTP API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/` | Serves the dashboard HTML. |
| `GET` | `/static/*` | Serves the dashboard JavaScript and CSS. |
| `GET` | `/health` | Returns the service health status. |
| `GET` | `/api/capacity` | Returns the latest per-deployment snapshot. |
| `GET` | `/api/distribution` | Returns historical prompt distribution from PostgreSQL. |

`/api/distribution` accepts `hours` from 1 to 168 and an optional `model_group` filter.

## 🗂️ Project structure

```text
/
├── app.py                         # FastAPI service, discovery, collector, and API
├── index.html                     # Dashboard markup
├── app.js                         # Dashboard rendering and refresh logic
├── styles.css                     # Dashboard layout and themes
├── _run.sh                        # Local environment setup and service startup
├── requirements.txt               # Python runtime dependencies
├── pyproject.toml                 # Project metadata
├── .env.example                   # Example configuration
├── docs/
│   ├── promo/                      # Project cards and promotional artwork
│   │   ├── litellm-vllm-monitor-banner.png
│   │   ├── litellm-vllm-monitor-card.png
│   │   └── litellm-vllm-monitor-card-alt.png
│   └── screenshots/                # Dashboard previews
│       └── dashboard-live.gif      # Dark live preview
├── tests/
│   └── test_app.py                # Collector and metric parsing tests
```

## 🧪 Tests

Run the unit tests with:

```bash
python -m unittest discover -s tests -v
```

The tests cover Prometheus parsing, metric aggregation, cache percentage conversion, TTFT counter inputs, metrics URL derivation, and explicit target configuration.

## ⚠️ Limitations

- The monitor is not a LiteLLM router and does not change request distribution.
- It does not intercept prompts or maintain a request-level ledger.
- TTFT, prefix hit rate, and MTP acceptance use counter deltas held in process memory.
- Counter resets, vLLM restarts, or monitor restarts reset the interval baseline.
- Total KV-cache capacity must be configured separately when it is needed.
- PostgreSQL distribution is unavailable when database connectivity or credentials are missing.
- The LiteLLM discovery format and vLLM metric names depend on the versions in use. Explicit target configuration is available for incompatible deployments.

## License

This project is provided for personal, educational, and experimental use.
