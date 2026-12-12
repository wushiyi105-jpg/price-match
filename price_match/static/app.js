const $ = (id) => document.getElementById(id);

function setStatus(text, isError) {
  const el = $("status");
  if (!el) return;
  el.textContent = text || "";
  el.className = "status" + (isError ? " error" : "");
}

function inline(text) {
  return text.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
             .replace(/`(.+?)`/g, "<code>$1</code>");
}

function renderMarkdown(md) {
  const lines = String(md || "").split("\n");
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (/^\|/.test(line)) {
      const rows = [];
      while (i < lines.length && /^\|/.test(lines[i])) { rows.push(lines[i]); i += 1; }
      const cells = rows.map((r) => r.split("|").slice(1, -1).map((c) => c.trim()));
      const body = cells.filter((r) => !r.every((c) => /^-+$/.test(c.replace(/:/g, ""))));
      const head = body.shift() || [];
      let html = "<table><thead><tr>" + head.map((c) => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>";
      for (const row of body) html += "<tr>" + row.map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>";
      out.push(html + "</tbody></table>");
      continue;
    }
    if (/^## /.test(line)) {
      out.push(`<h2>${inline(line.slice(3))}</h2>`);
    } else if (/^# /.test(line)) {
      out.push(`<h1>${inline(line.slice(2))}</h1>`);
    } else if (/^- /.test(line)) {
      const items = [];
      while (i < lines.length && /^- /.test(lines[i])) { items.push(lines[i].slice(2)); i += 1; }
      out.push("<ul>" + items.map((t) => `<li>${inline(t)}</li>`).join("") + "</ul>");
      continue;
    } else if (line.trim()) {
      out.push(`<p>${inline(line)}</p>`);
    }
    i += 1;
  }
  return out.join("\n");
}

function readList(id) {
  return $(id).value.split("\n").map((s) => s.trim()).filter(Boolean);
}

function fillEdit(output) {
  const pick = (output.comparison || {}).pick || {};
  $("edit-reasons").value = (pick.reasons || []).join("\n");
  $("edit-cautions").value = (pick.cautions || []).join("\n");
}
