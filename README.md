# LiteLLM vLLM Monitor

Read-only monitor for vLLM deployment health, capacity and traffic. It is deliberately a separate process and does not participate in LiteLLM request routing.

## Preview

The previews use safe mock metrics with real model and deployment names. Hostnames are replaced with `example.com`.

![Light theme](docs/screenshots/dashboard-light.png)

![Dark theme](docs/screenshots/dashboard-dark.png)

Dark live preview: [dashboard-live.gif](docs/screenshots/dashboard-live.gif)

![Dark live monitor](docs/screenshots/dashboard-live.gif)

## Local run

```powershell
$env:LITELLM_PROXY_URL = "http://localhost:4000"
$env:LITELLM_MASTER_KEY = "sk-..."
uvicorn app:app --app-dir vllm_capacity_plugin --host 127.0.0.1 --port 8090
```

The collector calls LiteLLM `/model/info`, derives `/metrics` from each deployment `api_base`, and polls the endpoints asynchronously. If discovery fails, `VLLM_TARGETS_JSON` can provide an explicit fallback:

```json
[
  {"model_name":"qwen", "api_base":"http://vllm-a:8000"},
  {"model_name":"qwen", "api_base":"http://vllm-b:8000"}
]
```

Use `VLLM_METRICS_URLS_JSON` when the metrics endpoint is not `api_base/metrics`:

```json
{"qwen-a":"http://vllm-a:8000/metrics", "qwen-b":"http://vllm-b:8000/metrics"}
```

Do not pass LiteLLM or vLLM API keys to the browser. If all vLLM deployments use one key, set `VLLM_API_KEY` for server-side bearer authentication. `VLLM_METRICS_TOKENS_JSON` remains available when deployments use different keys.

Set `VLLM_KV_CACHE_TOKENS` to the estimated total KV-cache capacity in tokens (for example, `6.40 * 262144 = 1677722`, based on the vLLM startup message). For different capacities, use `VLLM_KV_CACHE_TOKENS_JSON` keyed by deployment ID or model name. The old names `VLLM_TOTAL_CONTEXT_TOKENS` and `VLLM_TOTAL_CONTEXT_TOKENS_JSON` remain accepted as compatibility aliases. This is separate from the per-user context returned by `/v1/models`.

The optional prompt distribution table reads `LiteLLM_SpendLogs` from PostgreSQL and groups requests by `api_base`. Configure `POSTGRES_HOST` (the Docker service name only works when the plugin shares the Docker network), or use `POSTGRES_DSN`. The plugin performs only a time-bounded aggregate `SELECT`; if PostgreSQL is not configured or unavailable, the vLLM dashboard continues working and the distribution table reports that it is unavailable.

## LiteLLM UI registration

Register the service as an external plugin in LiteLLM `general_settings`:

```yaml
general_settings:
  plugins:
    - name: vllm-capacity
      display_name: vLLM Capacity
      url: http://vllm-capacity-plugin:8080
```

This demo exposes only `GET /health`, `GET /api/capacity`, and the read-only HTML page.

The Requests values map to vLLM gauges and counters: Active uses `vllm:num_requests_running`, Queued uses `vllm:num_requests_waiting`, Preempt uses `vllm:num_preemptions_total`, and Total uses the completed-request counter when the vLLM version exposes it. TTFT is calculated from the change in `vllm:time_to_first_token_seconds_sum` divided by the change in `vllm:time_to_first_token_seconds_count`, shown in milliseconds. The arrow compares the current interval with the previous interval; a change under 5% is shown as stable.
