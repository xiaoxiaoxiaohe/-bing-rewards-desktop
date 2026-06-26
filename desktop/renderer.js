const API = "http://127.0.0.1:8765/api";

const state = {
  view: "dashboard",
  accountsQuery: "",
  settings: {}
};

const titles = {
  dashboard: ["总览", "查看今日执行、失败账号和兑换提醒"],
  accounts: ["账号管理", "导入、筛选、启停账号并查看积分状态"],
  tasks: ["任务队列", "按智能优先级分批执行，失败可重试"],
  points: ["积分日志", "查看每次任务完成后的积分快照"],
  logs: ["运行日志", "排查登录、搜索、积分读取和人工处理原因"],
  settings: ["设置", "调整并发、模式、搜索间隔和兑换门槛"]
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("visible");
  setTimeout(() => toast.classList.remove("visible"), 2600);
}

async function api(path, options = {}) {
  const response = await fetch(`${API}${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }
  return response.json();
}

async function checkHealth() {
  try {
    await api("/health");
    $("#api-status").textContent = "后台已连接";
    $("#api-status").className = "api-status ok";
    return true;
  } catch (error) {
    $("#api-status").textContent = "等待后台";
    $("#api-status").className = "api-status bad";
    return false;
  }
}

async function refreshAll() {
  if (!(await checkHealth())) return;
  await Promise.all([
    loadDashboard(),
    loadAccounts(),
    loadTasks(),
    loadPoints(),
    loadLogs(),
    loadSettings()
  ]);
}

function switchView(view) {
  state.view = view;
  $$(".nav-item").forEach((button) => {
    button.classList.toggle("active", button.dataset.view === view);
  });
  $$(".view").forEach((section) => {
    section.classList.toggle("active", section.id === `${view}-view`);
  });
  const [title, subtitle] = titles[view];
  $("#view-title").textContent = title;
  $("#view-subtitle").textContent = subtitle;
}

async function loadDashboard() {
  const dashboard = await api("/dashboard");
  $("#metric-accounts").textContent = dashboard.accounts;
  $("#metric-completed").textContent = dashboard.completed;
  $("#metric-failed").textContent = dashboard.failed;
  $("#metric-ready").textContent = dashboard.coupon_ready;

  const ready = await api("/points/coupon-ready");
  $("#ready-table").innerHTML = ready.slice(0, 20).map(renderReadyRow).join("") || emptyRow(5);

  const tasks = await api("/tasks?limit=8");
  $("#recent-tasks").innerHTML = tasks.map(renderTaskCard).join("") || emptyList("暂无任务");
}

async function loadAccounts() {
  const query = state.accountsQuery ? `&query=${encodeURIComponent(state.accountsQuery)}` : "";
  const result = await api(`/accounts?page=1&page_size=100${query}`);
  $("#accounts-table").innerHTML =
    result.items.map(renderAccountRow).join("") || emptyRow(8);
}

async function loadTasks() {
  const tasks = await api("/tasks?limit=200");
  $("#tasks-table").innerHTML = tasks.map(renderTaskRow).join("") || emptyRow(8);
}

async function loadPoints() {
  const points = await api("/points/history?limit=300");
  $("#points-table").innerHTML = points.map(renderPointRow).join("") || emptyRow(7);
}

async function loadLogs() {
  const logs = await api("/logs?limit=300");
  $("#logs-list").innerHTML = logs.map(renderLogLine).join("") || emptyList("暂无日志");
}

async function loadSettings() {
  state.settings = await api("/settings");
  const form = $("#settings-form");
  for (const [key, value] of Object.entries(state.settings)) {
    const field = form.elements[key];
    if (!field) continue;
    if (field.type === "checkbox") {
      field.checked = Boolean(value);
    } else {
      field.value = value ?? "";
    }
  }
}

function renderReadyRow(account) {
  const target = account.coupon_tims_ready ? "Tims 30" : "20 元券";
  return `
    <tr>
      <td class="email-cell">${escapeHtml(account.email)}</td>
      <td>${escapeHtml(account.group_name)}</td>
      <td>${account.total_points}</td>
      <td>${account.streak_days} 天</td>
      <td>${target}</td>
    </tr>
  `;
}

function renderTaskCard(task) {
  return `
    <div class="event-item">
      <div>
        <strong>${escapeHtml(task.email)}</strong>
        <span>${escapeHtml(task.message || task.group_name || "")}</span>
      </div>
      ${statusBadge(task.status)}
    </div>
  `;
}

function renderAccountRow(account) {
  return `
    <tr>
      <td class="email-cell">${escapeHtml(account.email)}</td>
      <td>${escapeHtml(account.group_name)}</td>
      <td>${escapeHtml(account.network_group)}</td>
      <td>${escapeHtml(account.expected_ip || "-")}</td>
      <td>${statusBadge(account.status)}</td>
      <td>${account.total_points}</td>
      <td>${account.today_points}</td>
      <td>${account.streak_days}</td>
      <td>${account.enabled ? "是" : "否"}</td>
      <td>
        <button class="ghost-button" data-action="toggle-account" data-id="${account.id}" data-enabled="${account.enabled}">
          ${account.enabled ? "停用" : "启用"}
        </button>
        <button class="ghost-button" data-action="run-account" data-id="${account.id}">运行</button>
      </td>
    </tr>
  `;
}

function renderTaskRow(task) {
  return `
    <tr>
      <td>${task.id}</td>
      <td class="email-cell">${escapeHtml(task.email)}</td>
      <td>${escapeHtml(task.group_name)}</td>
      <td>${statusBadge(task.status)}</td>
      <td>${formatTime(task.started_at)}</td>
      <td>${formatTime(task.finished_at)}</td>
      <td title="${escapeHtml(task.message || "")}">${escapeHtml(truncate(task.message || "", 64))}</td>
      <td>
        <button class="ghost-button" data-action="retry-task" data-id="${task.id}">重试</button>
      </td>
    </tr>
  `;
}

function renderPointRow(point) {
  return `
    <tr>
      <td class="email-cell">${escapeHtml(point.email)}</td>
      <td>${point.total_points}</td>
      <td>${point.today_points}</td>
      <td>${point.streak_days}</td>
      <td>${point.eligible_20 ? "达标" : "未达标"}</td>
      <td>${point.eligible_30 ? "达标" : "未达标"}</td>
      <td>${formatTime(point.captured_at)}</td>
    </tr>
  `;
}

function renderLogLine(log) {
  const level = String(log.level || "").toLowerCase();
  return `
    <div class="log-line">
      <span>${formatTime(log.created_at)}</span>
      <span class="level-${level}">${escapeHtml(log.level)}</span>
      <span>${escapeHtml(log.email || "-")}</span>
      <span>${escapeHtml(log.message || "")}</span>
    </div>
  `;
}

function statusBadge(status) {
  return `<span class="status ${status || "idle"}">${statusLabel(status)}</span>`;
}

function statusLabel(status) {
  const labels = {
    idle: "空闲",
    queued: "排队",
    running: "运行中",
    completed: "完成",
    succeeded: "成功",
    failed: "失败",
    needs_attention: "需人工处理"
    ,
    needs_network_switch: "代理/网络不可用",
    stopped: "已停止"
  };
  return labels[status] || status || "未知";
}

function emptyRow(colspan) {
  return `<tr><td colspan="${colspan}">暂无数据</td></tr>`;
}

function emptyList(text) {
  return `<div class="event-item"><span>${text}</span></div>`;
}

function formatTime(value) {
  if (!value) return "-";
  return String(value).replace("T", " ").slice(0, 19);
}

function truncate(value, max) {
  return value.length > max ? `${value.slice(0, max)}...` : value;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function importAccounts() {
  const selected = await window.desktopBridge.openImportFile();
  if (!selected) return;
  const bytes = Uint8Array.from(atob(selected.bytes), (char) => char.charCodeAt(0));
  const blob = new Blob([bytes]);
  const formData = new FormData();
  formData.append("file", blob, selected.name);
  const response = await fetch(`${API}/import?commit=true`, {
    method: "POST",
    body: formData
  });
  if (!response.ok) {
    throw new Error(await response.text());
  }
  const payload = await response.json();
  showToast(`导入完成：新增 ${payload.result.created}，更新 ${payload.result.updated}`);
  await refreshAll();
}

async function addAccount(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const payload = Object.fromEntries(new FormData(form).entries());
  payload.enabled = true;
  await api("/accounts", {
    method: "POST",
    body: JSON.stringify(payload)
  });
  $("#account-dialog").close();
  form.reset();
  showToast("账号已保存");
  await refreshAll();
}

async function handleTableAction(event) {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const id = Number(button.dataset.id);
  const action = button.dataset.action;
  if (action === "toggle-account") {
    const enabled = button.dataset.enabled !== "true";
    await api(`/accounts/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ enabled })
    });
    showToast(enabled ? "账号已启用" : "账号已停用");
  }
  if (action === "run-account") {
    await api("/tasks/start", {
      method: "POST",
      body: JSON.stringify({ account_ids: [id] })
    });
    showToast("已加入队列");
  }
  if (action === "retry-task") {
    await api(`/tasks/${id}/retry`, { method: "POST", body: "{}" });
    showToast("已重新排队");
  }
  await refreshAll();
}

async function saveSettings(event) {
  event.preventDefault();
  const form = event.currentTarget;
  await saveSettingsForm(form);
  showToast("设置已保存");
  await loadSettings();
}

function collectSettingsPayload(form) {
  const payload = {};
  for (const element of form.elements) {
    if (!element.name) continue;
    if (element.type === "checkbox") {
      payload[element.name] = element.checked;
    } else if (element.type === "number") {
      payload[element.name] = element.value.trim() === "" ? "" : Number(element.value);
    } else {
      payload[element.name] = element.value;
    }
  }
  return payload;
}

async function saveSettingsForm(form) {
  const payload = collectSettingsPayload(form);
  await api("/settings", {
    method: "PATCH",
    body: JSON.stringify(payload)
  });
}

async function testProxySettings() {
  const form = $("#settings-form");
  const resultBox = $("#proxy-test-result");
  resultBox.textContent = "正在保存设置并测试代理...";
  resultBox.className = "proxy-test-output settings-wide visible";
  await saveSettingsForm(form);
  const result = await api("/proxy/test", { method: "POST", body: "{}" });
  renderProxyTestResult(result);
  showToast(result.ok ? "代理测试通过" : "代理测试失败");
  await loadSettings();
}

function renderProxyTestResult(result) {
  const resultBox = $("#proxy-test-result");
  const proxy = result.proxy
    ? `${result.proxy.protocol}://${result.proxy.host}:${result.proxy.port} auth=${result.proxy.auth}`
    : "未获取到代理";
  const lines = [`代理: ${proxy}`];
  for (const target of result.targets || []) {
    const status = target.status_code || "-";
    const marker = target.ok ? "OK" : "FAIL";
    const error = target.error ? ` ${target.error}` : "";
    lines.push(`${marker} ${status} ${target.url}${error}`);
  }
  resultBox.textContent = lines.join("\n");
  resultBox.className = `proxy-test-output settings-wide visible${result.ok ? "" : " bad"}`;
}

function bindEvents() {
  $$(".nav-item").forEach((button) => {
    button.addEventListener("click", () => switchView(button.dataset.view));
  });
  $("#refresh-button").addEventListener("click", refreshAll);
  $("#start-button").addEventListener("click", async () => {
    await api("/tasks/start", { method: "POST", body: "{}" });
    showToast("全部启用账号已加入队列");
    await refreshAll();
  });
  $("#stop-button").addEventListener("click", async () => {
    await api("/tasks/stop", { method: "POST", body: "{}" });
    showToast("已停止全部任务");
    await refreshAll();
  });
  $("#start-limit-button").addEventListener("click", async () => {
    await api("/tasks/start", { method: "POST", body: JSON.stringify({ limit: 50 }) });
    showToast("前 50 个优先账号已加入队列");
    await refreshAll();
  });
  $("#pause-button").addEventListener("click", async () => {
    await api("/tasks/stop", { method: "POST", body: "{}" });
    showToast("已停止全部任务");
    await refreshAll();
  });
  $("#import-button").addEventListener("click", () => importAccounts().catch(showError));
  $("#add-account-button").addEventListener("click", () => $("#account-dialog").showModal());
  $("#account-form").addEventListener("submit", (event) => addAccount(event).catch(showError));
  $("#settings-form").addEventListener("submit", (event) => saveSettings(event).catch(showError));
  $("#proxy-test-button").addEventListener("click", () => testProxySettings().catch(showError));
  $("#account-search").addEventListener("input", async (event) => {
    state.accountsQuery = event.target.value.trim();
    await loadAccounts();
  });
  document.body.addEventListener("click", (event) => handleTableAction(event).catch(showError));
}

function showError(error) {
  console.error(error);
  showToast(error.message || String(error));
}

bindEvents();
switchView("dashboard");
refreshAll();
setInterval(() => {
  if (state.view === "tasks" || state.view === "dashboard" || state.view === "logs") {
    refreshAll().catch(() => {});
  }
}, 5000);
