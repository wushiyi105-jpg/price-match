let currentId = null;

async function loadSample() {
  const resp = await fetch("/sample");
  const data = await resp.json();
  $("case-input").value = JSON.stringify(data, null, 2);
  setStatus("样例已载入，可直接运行代理复核。");
}

async function runReview() {
  let payload;
  try { payload = JSON.parse($("case-input").value); }
  catch (err) { setStatus("案例 JSON 解析失败：" + err.message, true); return; }
  $("btn-run").disabled = true;
  setStatus("规划器正在查工具、确认同款并组织比较…");
  try {
    const resp = await fetch("/agent/reviews", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) {
      setStatus("失败：" + JSON.stringify(data.detail), true);
      return;
    }
    currentId = data.review_id;
    $("card").innerHTML = renderMarkdown(data.card);
    setStatus("代理复核完成：" + data.review_id + "｜工具调用 " + (data.plan_summary || {}).tool_calls);
    await refreshDetail();
    await loadHistory();
  } finally {
    $("btn-run").disabled = false;
  }
}

async function refreshDetail() {
  if (!currentId) return;
  const resp = await fetch(`/reviews/${currentId}`);
  if (!resp.ok) { setStatus("无法读取复核 " + currentId, true); return; }
  const review = await resp.json();
  const counts = review.hard_facts.counts;
  $("meta").innerHTML =
    `<span>复核编号：${review.review_id}</span><span>状态：${review.status}</span>` +
    `<span>候选池：${counts.pool}/${counts.offers}</span><span>改写：${review.edited ? "是" : "否"}</span>` +
    `<span><a href="/detail/${review.review_id}">详情页</a></span>`;
  $("card").innerHTML = renderMarkdown(review.card_markdown);
  fillEdit(review.model_output);
}

async function saveEdit() {
  if (!currentId) { setStatus("请先运行一次复核。", true); return; }
  const body = { reasons: readList("edit-reasons"), cautions: readList("edit-cautions") };
  const resp = await fetch(`/reviews/${currentId}/edits`, {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  const data = await resp.json();
  if (!resp.ok) { setStatus("改写未通过：" + JSON.stringify(data.detail), true); return; }
  currentId = data.review_id;
  setStatus("改写已保存并通过全部门禁：" + currentId);
  await refreshDetail();
  await loadHistory();
}

async function confirmReview() {
  if (!currentId) { setStatus("请先运行一次复核。", true); return; }
  const resp = await fetch(`/reviews/${currentId}/confirm`, { method: "POST" });
  const data = await resp.json();
  if (!resp.ok) { setStatus("确认失败：" + JSON.stringify(data.detail), true); return; }
  setStatus("已确认定稿：" + data.review_id);
  await refreshDetail();
  await loadHistory();
}

async function loadHistory() {
  const resp = await fetch("/reviews");
  const items = await resp.json();
  if (!items.length) { $("history").textContent = "暂无记录"; return items; }
  $("history").innerHTML = items.map((item) =>
    `<div data-id="${item.review_id}">${item.created_at}｜${item.review_id}｜${item.status}` +
    `｜候选 ${item.pool}｜推荐 ${item.pick || "—"}</div>`).join("");
  $("history").querySelectorAll("div[data-id]").forEach((node) => {
    node.addEventListener("click", async () => {
      currentId = node.getAttribute("data-id");
      await refreshDetail();
      setStatus("已载入 " + currentId);
    });
  });
  return items;
}

$("btn-sample").addEventListener("click", loadSample);
$("btn-run").addEventListener("click", runReview);
$("btn-clear").addEventListener("click", () => { $("case-input").value = ""; setStatus(""); });
$("btn-edit").addEventListener("click", saveEdit);
$("btn-confirm").addEventListener("click", confirmReview);

(async function boot() {
  const items = await loadHistory();
  if (items && items.length) {
    currentId = items[0].review_id;
    await refreshDetail();
  }
})();
