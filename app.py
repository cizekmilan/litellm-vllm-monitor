from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx
from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles


@dataclass(frozen=True, slots=True)
class Target:
    target_id: str
    model_name: str
    api_base: str | None
    metrics_url: str
    headers: dict[str, str]
    kv_cache_capacity_tokens: int | None


@dataclass(frozen=True, slots=True)
class Snapshot:
    target_id: str
    model_name: str
    metrics_url: str
    kv_cache_usage_perc: float | None
    prefix_hit_rate: float | None
    requests_running: float | None
    requests_waiting: float | None
    preemptions_total: float | None
    context_tokens_per_user: int | None
    context_error: str | None
    kv_cache_capacity_tokens: int | None
    total_requests_completed: float | None
    ttft_ms: float | None
    ttft_trend: str | None
    ttft_window: str | None
    ttft_history: tuple[float | None, ...]
    health_status: str | None
    mtp_acceptance_rate: float | None
    observed_at: float | None
    error: str | None


def _json_env(name: str, default: object) -> object:
    raw: Final[str | None] = os.getenv(name)
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _number_env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _metric_values(text: str) -> dict[str, tuple[float, ...]]:
    values: dict[str, list[float]] = {}
    for line in text.splitlines():
        stripped: Final[str] = line.strip()
        if not stripped or stripped.startswith("#") or " " not in stripped:
            continue
        metric, raw_value = stripped.split(None, 1)
        name: Final[str] = metric.split("{", 1)[0]
        try:
            value: Final[float] = float(raw_value.split(None, 1)[0])
        except ValueError:
            continue
        values.setdefault(name, []).append(value)
    return {name: tuple(items) for name, items in values.items()}


def _metric_sum(metrics: dict[str, tuple[float, ...]], names: tuple[str, ...]) -> float | None:
    values: Final[list[float]] = [value for name in names for value in metrics.get(name, ())]
    return sum(values) if values else None


def _metric_max(metrics: dict[str, tuple[float, ...]], names: tuple[str, ...]) -> float | None:
    values: Final[list[float]] = [value for name in names for value in metrics.get(name, ())]
    return max(values) if values else None


def _metric_percentage(metrics: dict[str, tuple[float, ...]], names: tuple[str, ...]) -> float | None:
    value = _metric_max(metrics, names)
    if value is None:
        return None
    return value * 100 if 0 <= value <= 1 else value


def _optional_number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _default_metrics_url(api_base: str) -> str:
    base: Final[str] = api_base.rstrip("/")
    return f"{base.removesuffix('/v1')}/metrics"


def _default_models_url(api_base: str) -> str:
    base: Final[str] = api_base.rstrip("/")
    return f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"


def _default_health_url(api_base: str) -> str:
    base: Final[str] = api_base.rstrip("/")
    return f"{base.removesuffix('/v1')}/health"


def _rows_from_model_info(payload: object) -> tuple[dict[str, object], ...]:
    if isinstance(payload, dict):
        data: object = payload.get("data", ())
    else:
        data = payload
    if not isinstance(data, list):
        return ()
    return tuple(row for row in data if isinstance(row, dict))


def _targets_from_rows(rows: tuple[dict[str, object], ...]) -> tuple[Target, ...]:
    metric_urls: Final[object] = _json_env("VLLM_METRICS_URLS_JSON", {})
    metric_tokens: Final[object] = _json_env("VLLM_METRICS_TOKENS_JSON", {})
    capacity_limits: Final[object] = _json_env("VLLM_KV_CACHE_TOKENS_JSON", {})
    legacy_context_limits: Final[object] = _json_env("VLLM_TOTAL_CONTEXT_TOKENS_JSON", {})
    configured_urls: Final[dict[str, object]] = metric_urls if isinstance(metric_urls, dict) else {}
    configured_tokens: Final[dict[str, object]] = metric_tokens if isinstance(metric_tokens, dict) else {}
    configured_capacity_limits: Final[dict[str, object]] = capacity_limits if isinstance(capacity_limits, dict) else {}
    legacy_capacity_limits: Final[dict[str, object]] = (
        legacy_context_limits if isinstance(legacy_context_limits, dict) else {}
    )
    shared_token: Final[str | None] = os.getenv("VLLM_API_KEY")
    shared_capacity_raw: Final[str] = os.getenv(
        "VLLM_KV_CACHE_TOKENS", os.getenv("VLLM_TOTAL_CONTEXT_TOKENS", "")
    )
    shared_capacity: Final[int | None] = (
        int(shared_capacity_raw) if shared_capacity_raw.isdigit() else None
    )
    targets: list[Target] = []
    for row in rows:
        params: object = row.get("litellm_params", {})
        params_dict: dict[str, object] = params if isinstance(params, dict) else {}
        model_name: object = row.get("model_name") or row.get("model") or params_dict.get("model")
        api_base: object = params_dict.get("api_base") or row.get("api_base")
        if not isinstance(model_name, str) or not model_name:
            continue
        model_info: object = row.get("model_info")
        model_info_dict: dict[str, object] = model_info if isinstance(model_info, dict) else {}
        target_id: Final[str] = str(row.get("id") or model_info_dict.get("id") or "")
        resolved_id: Final[str] = target_id or model_name
        base: Final[str | None] = api_base if isinstance(api_base, str) and api_base else None
        configured_url: object = row.get("metrics_url") or configured_urls.get(
            resolved_id, configured_urls.get(model_name)
        )
        metrics_url: Final[str] = (
            configured_url
            if isinstance(configured_url, str) and configured_url
            else _default_metrics_url(base) if base else ""
        )
        if not metrics_url:
            continue
        configured_token: object = configured_tokens.get(resolved_id, configured_tokens.get(model_name)) or shared_token
        headers: Final[dict[str, str]] = (
            {"Authorization": f"Bearer {configured_token}"}
            if isinstance(configured_token, str) and configured_token
            else {}
        )
        raw_capacity: object = configured_capacity_limits.get(
            resolved_id,
            configured_capacity_limits.get(
                model_name,
                legacy_capacity_limits.get(resolved_id, legacy_capacity_limits.get(model_name)),
            ),
        )
        capacity_number = _optional_number(raw_capacity)
        kv_cache_capacity: int | None = (
            int(capacity_number) if capacity_number is not None else shared_capacity
        )
        targets.append(Target(resolved_id, model_name, base, metrics_url, headers, kv_cache_capacity))
    return tuple(targets)


def _targets_from_env() -> tuple[Target, ...]:
    configured: Final[object] = _json_env("VLLM_TARGETS_JSON", [])
    if not isinstance(configured, list):
        return ()
    rows: Final[tuple[dict[str, object], ...]] = tuple(item for item in configured if isinstance(item, dict))
    return _targets_from_rows(rows)


class CapacityStore:
    def __init__(self) -> None:
        self._snapshots: dict[str, Snapshot] = {}
        self._ttft_baselines: dict[str, tuple[float, float]] = {}
        self._ttft_history: dict[str, list[float | None]] = {}
        self._mtp_baselines: dict[str, tuple[float, float]] = {}
        self._prefix_baselines: dict[str, tuple[float, float]] = {}
        self._targets: tuple[Target, ...] = ()
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(1.5, connect=0.5))
        self._poll_task: asyncio.Task[None] | None = None
        self._discovery_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._poll_task = asyncio.create_task(self._poll_loop())
        self._discovery_task = asyncio.create_task(self._discovery_loop())

    async def stop(self) -> None:
        tasks: Final[tuple[asyncio.Task[None] | None, ...]] = (self._poll_task, self._discovery_task)
        for task in tasks:
            if task is not None:
                task.cancel()
        for task in tasks:
            if task is not None:
                await asyncio.gather(task, return_exceptions=True)
        await self._client.aclose()

    async def _discovery_loop(self) -> None:
        interval: Final[float] = _number_env("DISCOVERY_INTERVAL_SECONDS", 30.0)
        while True:
            await self._discover()
            await asyncio.sleep(max(interval, 5.0))

    async def _discover(self) -> None:
        proxy_url: Final[str] = os.getenv("LITELLM_PROXY_URL", "http://localhost:4000").rstrip("/")
        headers: Final[dict[str, str]] = {}
        master_key: Final[str | None] = os.getenv("LITELLM_MASTER_KEY")
        if master_key:
            headers["Authorization"] = f"Bearer {master_key}"
        try:
            response: Final[httpx.Response] = await self._client.get(f"{proxy_url}/model/info", headers=headers)
            response.raise_for_status()
            targets: Final[tuple[Target, ...]] = _targets_from_rows(_rows_from_model_info(response.json()))
            self._targets = targets or _targets_from_env()
            target_ids: Final[set[str]] = {target.target_id for target in self._targets}
            self._snapshots = {
                target_id: snapshot for target_id, snapshot in self._snapshots.items() if target_id in target_ids
            }
        except (httpx.HTTPError, ValueError, TypeError):
            self._targets = _targets_from_env()

    async def _poll_loop(self) -> None:
        interval: Final[float] = _number_env("POLL_INTERVAL_SECONDS", 2.0)
        while True:
            await asyncio.gather(*(self._poll_target(target) for target in self._targets))
            await asyncio.sleep(max(interval, 0.5))

    async def _poll_target(self, target: Target) -> None:
        try:
            response: Final[httpx.Response] = await self._client.get(target.metrics_url, headers=target.headers)
            response.raise_for_status()
            metrics: Final[dict[str, tuple[float, ...]]] = _metric_values(response.text)
            context_tokens: int | None = None
            context_error: str | None = None
            health_status: str | None = None
            if target.api_base:
                try:
                    health_response: Final[httpx.Response] = await self._client.get(
                        _default_health_url(target.api_base), headers=target.headers
                    )
                    health_status = "healthy" if health_response.is_success else "unhealthy"
                except httpx.HTTPError:
                    health_status = "unhealthy"
                try:
                    models_response: Final[httpx.Response] = await self._client.get(
                        _default_models_url(target.api_base), headers=target.headers
                    )
                    models_response.raise_for_status()
                    models_payload: object = models_response.json()
                    model_data: object = models_payload.get("data", []) if isinstance(models_payload, dict) else []
                    if isinstance(model_data, list) and model_data and isinstance(model_data[0], dict):
                        raw_context: object = (
                            model_data[0].get("max_model_len")
                            or model_data[0].get("max_context_length")
                            or model_data[0].get("context_length")
                        )
                        if isinstance(raw_context, (int, float)):
                            context_tokens = int(raw_context)
                except (httpx.HTTPError, ValueError, TypeError):
                    context_error = "models unavailable"
            ttft_sum = _metric_sum(metrics, ("vllm:time_to_first_token_seconds_sum",))
            ttft_count = _metric_sum(metrics, ("vllm:time_to_first_token_seconds_count",))
            ttft_ms: float | None = None
            ttft_trend: str | None = None
            ttft_window: str | None = None
            new_ttft_sample = False
            if ttft_sum is not None and ttft_count is not None:
                previous_ttft = self._ttft_baselines.get(target.target_id)
                if previous_ttft is not None:
                    previous_snapshot = self._snapshots.get(target.target_id)
                    previous_sum, previous_count = previous_ttft
                    delta_sum = ttft_sum - previous_sum
                    delta_count = ttft_count - previous_count
                    if delta_sum >= 0 and delta_count > 0:
                        ttft_ms = delta_sum / delta_count * 1000
                        ttft_window = "interval"
                        new_ttft_sample = True
                        if previous_snapshot and previous_snapshot.ttft_ms is not None:
                            if ttft_ms > previous_snapshot.ttft_ms * 1.05:
                                ttft_trend = "up"
                            elif ttft_ms < previous_snapshot.ttft_ms * 0.95:
                                ttft_trend = "down"
                            else:
                                ttft_trend = "flat"
                    elif previous_snapshot and previous_snapshot.ttft_ms is not None:
                        ttft_ms = previous_snapshot.ttft_ms
                        ttft_window = previous_snapshot.ttft_window
                elif ttft_count > 0:
                    ttft_ms = ttft_sum / ttft_count * 1000
                    ttft_window = "cumulative"
                    new_ttft_sample = True
                self._ttft_baselines[target.target_id] = (ttft_sum, ttft_count)
            if ttft_sum is not None and ttft_count is not None:
                history = self._ttft_history.get(target.target_id)
                if new_ttft_sample and ttft_ms is not None:
                    history = self._ttft_history.setdefault(target.target_id, [])
                    history.append(ttft_ms)
                elif history is not None:
                    history.append(None)
                if history is not None:
                    del history[:-10]
            ttft_history = tuple(self._ttft_history.get(target.target_id, ()))
            prefix_hits = _metric_sum(metrics, ("vllm:prefix_cache_hits_total",))
            prefix_queries = _metric_sum(metrics, ("vllm:prefix_cache_queries_total",))
            prefix_hit_rate: float | None = None
            previous_prefix = self._prefix_baselines.get(target.target_id)
            if prefix_hits is not None and prefix_queries is not None:
                if previous_prefix is not None:
                    previous_hits, previous_queries = previous_prefix
                    hit_delta = prefix_hits - previous_hits
                    query_delta = prefix_queries - previous_queries
                    if query_delta > 0 and 0 <= hit_delta <= query_delta:
                        prefix_hit_rate = hit_delta / query_delta * 100
                self._prefix_baselines[target.target_id] = (prefix_hits, prefix_queries)
            if prefix_hit_rate is None:
                previous_snapshot = self._snapshots.get(target.target_id)
                prefix_hit_rate = previous_snapshot.prefix_hit_rate if previous_snapshot else None
            draft_tokens = _metric_sum(metrics, ("vllm:spec_decode_num_draft_tokens_total",))
            accepted_tokens = _metric_sum(metrics, ("vllm:spec_decode_num_accepted_tokens_total",))
            mtp_acceptance_rate: float | None = None
            previous_mtp = self._mtp_baselines.get(target.target_id)
            if draft_tokens is not None and accepted_tokens is not None:
                if previous_mtp is not None:
                    previous_drafts, previous_accepted = previous_mtp
                    draft_delta = draft_tokens - previous_drafts
                    accepted_delta = accepted_tokens - previous_accepted
                    if draft_delta > 0 and 0 <= accepted_delta <= draft_delta:
                        mtp_acceptance_rate = accepted_delta / draft_delta * 100
                self._mtp_baselines[target.target_id] = (draft_tokens, accepted_tokens)
            if mtp_acceptance_rate is None:
                previous_snapshot = self._snapshots.get(target.target_id)
                mtp_acceptance_rate = previous_snapshot.mtp_acceptance_rate if previous_snapshot else None
            self._snapshots[target.target_id] = Snapshot(
                target.target_id,
                target.model_name,
                target.metrics_url,
                _metric_percentage(metrics, ("vllm:kv_cache_usage_perc", "vllm:gpu_cache_usage_perc")),
                prefix_hit_rate,
                _metric_sum(metrics, ("vllm:num_requests_running",)),
                _metric_sum(metrics, ("vllm:num_requests_waiting", "vllm:num_requests_waiting_for_fsm")),
                _metric_sum(metrics, ("vllm:num_preemptions_total",)),
                context_tokens,
                context_error,
                target.kv_cache_capacity_tokens,
                _metric_sum(metrics, ("vllm:request_success_total", "vllm:requests_successful_total")),
                ttft_ms,
                ttft_trend,
                ttft_window,
                ttft_history,
                health_status,
                mtp_acceptance_rate,
                time.time(),
                None,
            )
        except (httpx.HTTPError, ValueError):
            previous: Final[Snapshot | None] = self._snapshots.get(target.target_id)
            self._snapshots[target.target_id] = Snapshot(
                target.target_id,
                target.model_name,
                target.metrics_url,
                previous.kv_cache_usage_perc if previous else None,
                previous.prefix_hit_rate if previous else None,
                previous.requests_running if previous else None,
                previous.requests_waiting if previous else None,
                previous.preemptions_total if previous else None,
                previous.context_tokens_per_user if previous else None,
                previous.context_error if previous else None,
                previous.kv_cache_capacity_tokens if previous else target.kv_cache_capacity_tokens,
                previous.total_requests_completed if previous else None,
                previous.ttft_ms if previous else None,
                previous.ttft_trend if previous else None,
                previous.ttft_window if previous else None,
                previous.ttft_history if previous else (),
                previous.health_status if previous else None,
                previous.mtp_acceptance_rate if previous else None,
                previous.observed_at if previous else None,
                "metrics unavailable",
            )

    def snapshot(self) -> tuple[dict[str, object], ...]:
        now: Final[float] = time.time()
        return tuple(
            {
                "target_id": snapshot.target_id,
                "model_name": snapshot.model_name,
                "metrics_url": snapshot.metrics_url,
                "kv_cache_usage_perc": snapshot.kv_cache_usage_perc,
                "prefix_hit_rate": snapshot.prefix_hit_rate,
                "requests_running": snapshot.requests_running,
                "requests_waiting": snapshot.requests_waiting,
                "preemptions_total": snapshot.preemptions_total,
                "context_tokens_per_user": snapshot.context_tokens_per_user,
                "context_error": snapshot.context_error,
                "kv_cache_capacity_tokens": snapshot.kv_cache_capacity_tokens,
                "total_requests_completed": snapshot.total_requests_completed,
                "ttft_ms": snapshot.ttft_ms,
                "ttft_trend": snapshot.ttft_trend,
                "ttft_window": snapshot.ttft_window,
                "ttft_history": snapshot.ttft_history,
                "health_status": snapshot.health_status,
                "mtp_acceptance_rate": snapshot.mtp_acceptance_rate,
                "observed_at": snapshot.observed_at,
                "age_seconds": now - snapshot.observed_at if snapshot.observed_at else None,
                "error": snapshot.error,
            }
            for snapshot in self._snapshots.values()
        )


store: Final = CapacityStore()
static_path: Final[Path] = Path(__file__).with_name("index.html")


@asynccontextmanager
async def lifespan(_: FastAPI):
    await store.start()
    yield
    await store.stop()


app: Final = FastAPI(title="vLLM Capacity", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent), name="static")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/capacity")
async def capacity() -> dict[str, object]:
    return {"data": store.snapshot()}


def _postgres_connection_info() -> dict[str, object] | str | None:
    dsn = os.getenv("POSTGRES_DSN") or os.getenv("DATABASE_URL")
    if dsn:
        return dsn
    host = os.getenv("POSTGRES_HOST")
    if not host:
        return None
    info: dict[str, object] = {
        "host": host,
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "dbname": os.getenv("POSTGRES_DB", "litellm"),
        "user": os.getenv("POSTGRES_USER", "postgres"),
        "connect_timeout": 2,
    }
    password = os.getenv("POSTGRES_PASSWORD")
    if password:
        info["password"] = password
    return info


@app.get("/api/distribution")
async def distribution(
    hours: int = Query(default=24, ge=1, le=168),
    model_group: str | None = Query(default=None),
) -> dict[str, object]:
    connection_info = _postgres_connection_info()
    if connection_info is None:
        return {"available": False, "error": "database not configured", "data": []}
    try:
        import psycopg

        query = '''
            WITH normalized AS (
                SELECT
                    COALESCE("model_group", '') AS model_group,
                    REGEXP_REPLACE(COALESCE(api_base, ''), '/v1(/(chat/completions|responses))?$', '') AS api_base,
                    COALESCE(prompt_tokens, 0)::bigint AS prompt_tokens
                FROM "LiteLLM_SpendLogs"
                WHERE "startTime" >= NOW() - (%s * INTERVAL '1 hour')
                  AND (%s::text IS NULL OR "model_group" = %s)
            ), multi_deployments AS (
                SELECT model_group
                FROM normalized
                WHERE api_base <> ''
                GROUP BY model_group
                HAVING COUNT(DISTINCT api_base) > 1
            )
            SELECT
                n.model_group,
                n.api_base,
                COUNT(*)::bigint AS prompts,
                SUM(n.prompt_tokens)::bigint AS prompt_tokens,
                ROUND(
                    COUNT(*) * 100.0 /
                    NULLIF(SUM(COUNT(*)) OVER (PARTITION BY n.model_group), 0),
                    2
                ) AS percentage
            FROM normalized AS n
            INNER JOIN multi_deployments AS m ON m.model_group = n.model_group
            GROUP BY n.model_group, n.api_base
            ORDER BY n.model_group, prompts DESC, n.api_base
        '''
        connection = (
            await psycopg.AsyncConnection.connect(connection_info)
            if isinstance(connection_info, str)
            else await psycopg.AsyncConnection.connect(**connection_info)
        )
        async with connection:
            async with connection.cursor() as cursor:
                await cursor.execute(query, (hours, model_group, model_group))
                rows = await cursor.fetchall()
        return {
            "available": True,
            "hours": hours,
            "model_group": model_group,
            "data": tuple(
                {
                    "model_group": row[0],
                    "api_base": row[1],
                    "prompts": int(row[2]),
                    "percentage": float(row[4]),
                    "prompt_tokens": int(row[3]),
                    "requests_per_hour": float(row[2]) / hours,
                    "prompt_tokens_per_hour": float(row[3]) / hours,
                }
                for row in rows
            ),
        }
    except Exception:
        return {"available": False, "error": "database unavailable", "data": []}


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return static_path.read_text(encoding="utf-8")
