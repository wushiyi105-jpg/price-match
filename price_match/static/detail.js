async function loadDetail() {
  const resp = await fetch(`/reviews/${window.REVIEW_ID}`);
  if (!resp.ok) { setStatus("无法读取复核 " + window.REVIEW_ID, true); return; }
  const review = await resp.json();
  const counts = review.hard_facts.counts;
  $("meta").innerHTML =
    `<span>复核编号：${review.review_id}</span><span>状态：${review.status}</span>` +
    `<span>候选池：${counts.pool}/${counts.offers}</span><span>推荐：${(review.model_output.comparison.pick || {}).offer_id}</span>`;
  $("card").innerHTML = renderMarkdown(review.card_markdown);
  $("digests").innerHTML =
    `input ${review.input_sha256.slice(0, 12)}<br>` +
    `facts ${review.hard_facts_sha256.slice(0, 12)}<br>` +
    `original ${(review.original_output_sha256 || review.model_output_sha256).slice(0, 12)}<br>` +
    `model ${review.model_output_sha256.slice(0, 12)}<br>` +
    `final ${review.final_sha256.slice(0, 12)}`;
  $("trace").textContent = review.plan_explanation || "该复核没有工具轨迹。";
}

async function confirmReview() {
  const resp = await fetch(`/reviews/${window.REVIEW_ID}/confirm`, { method: "POST" });
  const data = await resp.json();
  if (!resp.ok) { setStatus("确认失败：" + JSON.stringify(data.detail), true); return; }
  setStatus("已确认定稿：" + data.review_id);
  await loadDetail();
}

$("btn-confirm").addEventListener("click", confirmReview);
loadDetail();
