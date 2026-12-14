function render(view) {
  const sourceLabel = (value) => ({environment: "环境变量", app: "应用保存", none: "未配置"}[value] || value);
  const rows = [
    ["生效来源", view.effective_source === "environment" ? "环境变量优先" : "本地数据库"],
    ["生效 Base URL", view.effective_base_url || "未配置"],
    ["生效模型", view.effective_model || "未配置"],
    ["生效 Key", view.effective_key_masked || "未配置"],
    ["生效超时", (view.effective_timeout || "30") + " 秒"],
    ["字段来源", Object.entries(view.sources || {}).map(([k, v]) => `${k}=${sourceLabel(v)}`).join(" / ")],
    ["非空环境变量", (view.env_fields || []).join(", ") || "无"],
    ["应用保存 Base URL", view.saved_base_url || "未保存"],
    ["应用保存模型", view.saved_model || "未保存"],
    ["应用保存 Key", view.saved_key_masked || "未保存"],
    ["更新时间", view.updated_at || "—"],
  ];
  $("view").innerHTML = rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}

async function loadView() {
  const resp = await fetch("/api/settings");
  const view = await resp.json();
  render(view);
  $("base-url").value = view.base_url || "";
  $("model").value = view.model || "";
}

async function save() {
  const resp = await fetch("/api/settings", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      base_url: $("base-url").value.trim(),
      model: $("model").value.trim(),
      api_key: $("api-key").value.trim() || null,
    }),
  });
  const data = await resp.json();
  if (!resp.ok) { setStatus("保存失败：" + JSON.stringify(data.detail), true); return; }
  $("api-key").value = "";
  render(data);
  setStatus("设置已保存。");
}

async function probe() {
  setStatus("正在探测模型连通性…");
  const resp = await fetch("/api/settings/probe", { method: "POST" });
  const data = await resp.json();
  if (!resp.ok) { setStatus("探测失败：" + JSON.stringify(data.detail), true); return; }
  setStatus(`探测成功：${data.model}｜${data.elapsed_ms} ms`);
}

async function clearKey() {
  const resp = await fetch("/api/settings/clear-key", { method: "POST" });
  const data = await resp.json();
  render(data);
  setStatus("Key 已清除。");
}

$("btn-save").addEventListener("click", save);
$("btn-probe").addEventListener("click", probe);
$("btn-clear").addEventListener("click", clearKey);
loadView();
