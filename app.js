const rows = document.getElementById("rows");
const distributionRows = document.getElementById("distributionRows");
const distributionHours = document.getElementById("distributionHours");
const distributionModel = document.getElementById("distributionModel");
const trafficHeader = document.getElementById("trafficHeader");
const themeButton = document.getElementById("themeButton");
const themeButtonIcon = document.getElementById("themeButtonIcon");
const themeButtonLabel = document.getElementById("themeButtonLabel");
const themeMenu = document.getElementById("themeMenu");
const themeOptions = [...document.querySelectorAll("[data-theme-option]")];
const distributionStats = new Map();
const themeStorageKey = "vllm-monitor-theme";
const themeLabels = { auto: "System", light: "Light", dark: "Dark" };
const themeIcons = { auto: "◐", light: "☼", dark: "☾" };

const value = (item) => item === null || item === undefined ? "N/A" : Number.isInteger(item) ? item : item.toFixed(2);
const escapeHtml = (text) => String(text).replace(/[&<>'"]/g, (char) => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;","\"":"&quot;"}[char]));
const deploymentBase = (url) => String(url).replace(/\/metrics\/?$/, "").replace(/\/v1\/?$/, "");
const compact = (number) => number >= 1000000 ? `${(number / 1000000).toFixed(1)}M` : number >= 1000 ? `${(number / 1000).toFixed(1)}K` : `${Math.round(number)}`;
const periodLabel = () => ({"72":"3d", "168":"7d"}[distributionHours.value] || `${distributionHours.value}h`);

function applyTheme(theme) {
  if (theme === "light" || theme === "dark") {
    document.documentElement.dataset.theme = theme;
  } else {
    delete document.documentElement.dataset.theme;
  }
  localStorage.setItem(themeStorageKey, theme);
  themeButtonIcon.textContent = themeIcons[theme];
  themeButtonLabel.textContent = themeLabels[theme];
  themeOptions.forEach((option) => { option.setAttribute("aria-selected", String(option.dataset.themeOption === theme)); });
}

function closeThemeMenu() {
  themeMenu.hidden = true;
  themeButton.setAttribute("aria-expanded", "false");
}

function updateTrafficHeader() {
  trafficHeader.textContent = `Traffic / ${periodLabel()}`;
}

function renderTtftChart(history) {
  if (!Array.isArray(history) || history.length === 0) return "";
  const max = Math.max(...history.filter((sample) => sample !== null), 1);
  const bars = history.map((sample) => sample === null
    ? `<span class="ttft-bar ttft-idle" title="No completed requests in interval"></span>`
    : `<span class="ttft-bar" title="${sample.toFixed(1)} ms" style="height:${Math.max(2, sample / max * 28)}px"></span>`).join("");
  return `<div class="ttft-chart" aria-label="Last ${history.length} TTFT intervals">${bars}</div>`;
}

function updateModelOptions(data) {
  const deploymentsByModel = data.reduce((result, item) => {
    const model = String(item.model_name);
    const deployments = result.get(model) || new Set();
    deployments.add(String(item.metrics_url));
    result.set(model, deployments);
    return result;
  }, new Map());
  const modelNames = [...deploymentsByModel.entries()].filter(([, deployments]) => deployments.size > 1).map(([model]) => model).sort();
  const selectedModel = modelNames.includes(distributionModel.value) ? distributionModel.value : (modelNames[0] || "");
  distributionModel.innerHTML = modelNames.length
    ? modelNames.map((model) => `<option value="${escapeHtml(model)}">${escapeHtml(model)}</option>`).join("")
    : `<option value="">No multi-deployment model</option>`;
  distributionModel.value = selectedModel;
}

function renderCapacity(data) {
  const sorted = [...data].sort((left, right) => String(left.model_name).localeCompare(String(right.model_name)) || String(left.metrics_url).localeCompare(String(right.metrics_url)));
  const groups = sorted.reduce((result, item) => {
    const model = String(item.model_name);
    const group = result.get(model) || [];
    group.push(item);
    result.set(model, group);
    return result;
  }, new Map());
  rows.innerHTML = sorted.length ? [...groups.entries()].map(([model, items]) => {
    const groupRows = items.map((item) => {
      const kv = item.kv_cache_usage_perc;
      const age = item.age_seconds === null ? "N/A" : `${item.age_seconds.toFixed(1)} s`;
      const state = item.error ? `<span class="error">${escapeHtml(item.error)}</span>` : age;
      const fill = kv === null ? 0 : Math.min(100, Math.max(0, kv));
      const fillClass = kv !== null && kv >= 95 ? "fill fill-danger" : kv !== null && kv >= 80 ? "fill fill-warning" : "fill";
      const context = item.context_tokens_per_user === null ? (item.context_error || "N/A") : `${item.context_tokens_per_user.toLocaleString()} tokens`;
      const ttft = item.ttft_ms === null ? "N/A" : `${item.ttft_ms.toFixed(0)} ms ${item.ttft_trend === "up" ? "↑" : item.ttft_trend === "down" ? "↓" : item.ttft_trend === "flat" ? "→" : ""}`;
      const health = item.health_status === "healthy" ? `<span class="badge badge-ok">OK</span>` : item.health_status === "unhealthy" ? `<span class="badge badge-down">DOWN</span>` : `<span class="badge badge-na">N/A</span>`;
      const mtp = item.mtp_acceptance_rate === null ? "N/A" : `${item.mtp_acceptance_rate.toFixed(1)} %`;
      const traffic = item.model_name === distributionModel.value ? distributionStats.get(deploymentBase(item.metrics_url)) : null;
      const trafficText = traffic ? `${compact(traffic.prompts)} req<br>${compact(traffic.prompt_tokens)} tok` : "N/A";
      const prefixHit = item.prefix_hit_rate === null ? "N/A" : `${item.prefix_hit_rate.toFixed(1)} %`;
      const deploymentTitle = `Deployment ID: ${escapeHtml(item.target_id)}&#10;Context / user: ${escapeHtml(context)}`;
      return `<tr><td title="${deploymentTitle}"><strong>${escapeHtml(item.model_name)}</strong><br><code>${escapeHtml(item.metrics_url)}</code></td><td>${value(item.requests_running)}</td><td>${value(item.requests_waiting)}</td><td>${value(item.preemptions_total)}</td><td>${value(item.total_requests_completed)}</td><td>${trafficText}</td><td>${value(kv)}%<div class="bar"><div class="${fillClass}" style="width:${fill}%"></div></div></td><td>${escapeHtml(prefixHit)}</td><td>${escapeHtml(ttft)}${renderTtftChart(item.ttft_history)}</td><td>${escapeHtml(mtp)}</td><td>${health}</td><td>${state}</td></tr>`;
    }).join("");
    return `<tr class="group"><td colspan="12">${escapeHtml(model)} <span>(${items.length} deployment${items.length === 1 ? "" : "s"})</span></td></tr>${groupRows}`;
  }).join("") : `<tr><td colspan="12"><strong>No deployment</strong><br>LiteLLM discovery returned no deployment with an available metrics URL.</td></tr>`;
}

async function refreshCapacity() {
  try {
    const response = await fetch("/api/capacity", { cache: "no-store" });
    const payload = await response.json();
    updateModelOptions(payload.data);
    renderCapacity(payload.data);
  } catch (error) {
    rows.innerHTML = `<tr><td colspan="12" class="error">Collector unavailable</td></tr>`;
  }
}

async function refreshDistribution() {
  try {
    const params = new URLSearchParams({ hours: distributionHours.value, model_group: distributionModel.value });
    const response = await fetch(`/api/distribution?${params}`, { cache: "no-store" });
    const payload = await response.json();
    distributionStats.clear();
    if (!payload.available) {
      distributionRows.innerHTML = `<tr><td colspan="5" class="muted">Distribution unavailable: ${escapeHtml(payload.error || "unknown error")}</td></tr>`;
      return;
    }
    payload.data.forEach((item) => distributionStats.set(item.api_base, item));
    distributionRows.innerHTML = payload.data.length ? payload.data.map((item) => `<tr><td><strong>${escapeHtml(item.model_group || "N/A")}</strong></td><td><code>${escapeHtml(item.api_base || "N/A")}</code></td><td>${item.prompts.toLocaleString()}</td><td>${compact(item.prompt_tokens)} (${item.prompt_tokens.toLocaleString()})</td><td>${item.percentage.toFixed(2)} %</td></tr>`).join("") : `<tr><td colspan="5" class="muted">No records in this period.</td></tr>`;
  } catch (error) {
    distributionStats.clear();
    distributionRows.innerHTML = `<tr><td colspan="5" class="error">Distribution unavailable</td></tr>`;
  }
}

distributionHours.addEventListener("change", () => { updateTrafficHeader(); refreshDistribution(); });
distributionModel.addEventListener("change", refreshDistribution);
applyTheme(localStorage.getItem(themeStorageKey) || "auto");
themeButton.addEventListener("click", () => {
  const isOpen = !themeMenu.hidden;
  themeMenu.hidden = isOpen;
  themeButton.setAttribute("aria-expanded", String(!isOpen));
});
themeOptions.forEach((option) => option.addEventListener("click", () => {
  applyTheme(option.dataset.themeOption);
  closeThemeMenu();
}));
document.addEventListener("click", (event) => {
  if (!themeMenu.hidden && !event.target.closest(".theme-picker")) closeThemeMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeThemeMenu();
});
updateTrafficHeader();
refreshCapacity().then(refreshDistribution);
setInterval(refreshCapacity, 2000);
setInterval(refreshDistribution, 30000);
