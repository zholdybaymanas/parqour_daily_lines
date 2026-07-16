import io
import json
import os
import re
import sys
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ASANA_TOKEN = os.getenv("ASANA_TOKEN")
NETLIFY_TOKEN = os.getenv("NETLIFY_TOKEN")
NETLIFY_SITE_ID = os.getenv("NETLIFY_SITE_ID")

PROJECT_ID = "1209269161730390"
ASANA_BASE_URL = "https://app.asana.com/api/1.0"
TZ = ZoneInfo("Asia/Almaty")

ACTIVE_SECTIONS = [
    {"gid": "1209269161730393", "name": "Line - 1", "label": "Line-1"},
    {"gid": "1209269161730394", "name": "Line - 2", "label": "Line-2"},
    {"gid": "1216229169480428", "name": "Line 3 (Инженеры)", "label": "Line-3 Инженеры"},
    {"gid": "1209269161730395", "name": "Line 3 (DEV)", "label": "Line-3 DEV"},
    {"gid": "1216338066426884", "name": "Line 3 (Infra)", "label": "Line-3 Infra"},
]

NAME_MAP = {
    "Denis Chetertakov": "Денис Четвертаков",
    "Sergey Berezhnoy": "Сергей Бережной",
}

STRATEGIC_KEYWORDS = [
    "almaty towers", "aport east", "aport west", "carcity", "shm citymall",
    "mega alma-ata", "mega park", "mega planet", "mega silkway", "villa dei fiori",
    "аэропорт алматы", "аэропорт нур-султан", "караганды аэропорт",
    "аэропорт коркыт", "москва, спб", "бакорда", "астана. боровое",
    "поляна абылай", "алмарасан", "большой болектау", "малый болектау",
    "национальный парк бурабай", "бутаковка", "гнпп кокшетау",
    "колсай", "semei ormany", "чарын", "шалкар-1", "шалкар-2",
    "рынок семиречье", "трц globus", "мерей", "теннисный центр",
    "сэз восточные ворота", "трц евразия", "трц москва", "трц спутник",
    "хоргос мцпс", "khorgosprivateparking", "турген",
]

CAPRICIOUS_KEYWORDS = [
    "sensata city", "seifullin (sensata", "афд плаза", "afd plaza", "алм.жк афд",
]

TASK_FIELDS = ",".join([
    "gid", "name", "completed", "assignee.name", "permalink_url",
    "custom_fields.name", "custom_fields.display_value", "notes",
    "created_at", "modified_at",
])

DIVIDER_RE = re.compile(r"^-{3,}\s*$")
SKIP_LINE_RE = re.compile(r"^(Ticket ID:|Создано пользователем:|Parking ip:|https?://)", re.IGNORECASE)


class PublishError(Exception):
    pass


def asana_get(path, params=None):
    response = requests.get(
        f"{ASANA_BASE_URL}{path}",
        headers={"Authorization": f"Bearer {ASANA_TOKEN}"},
        params=params,
        timeout=60,
    )
    if not response.ok:
        raise PublishError(f"Asana API error {response.status_code}: {response.text[:500]}")
    return response.json()


def fetch_section_tasks(section_gid):
    tasks = []
    params = {"limit": 100, "opt_fields": TASK_FIELDS}
    while True:
        payload = asana_get(f"/sections/{section_gid}/tasks", params)
        tasks.extend(payload.get("data", []))
        offset = (payload.get("next_page") or {}).get("offset")
        if not offset:
            break
        params = dict(params)
        params["offset"] = offset
    return tasks


def get_custom_field(task, field_name):
    for field in task.get("custom_fields") or []:
        if (field.get("name") or "").strip().lower() == field_name.lower():
            value = field.get("display_value")
            return (value or "").strip() if value else ""
    return ""


def clean_name(name):
    name = name or ""
    if name.upper().startswith("[INCIDENT]"):
        return name[len("[INCIDENT]"):].lstrip()
    return name


def assignee_name(task):
    raw = (task.get("assignee") or {}).get("name")
    if not raw:
        return "Не назначен"
    return NAME_MAP.get(raw, raw)


def extract_description(notes):
    if not notes:
        return ""
    lines = notes.splitlines()
    last_divider = None
    for i, line in enumerate(lines):
        if DIVIDER_RE.match(line.strip()):
            last_divider = i
    if last_divider is not None:
        remainder = lines[last_divider + 1:]
    else:
        remainder = [line for line in lines if not SKIP_LINE_RE.match(line.strip())]
    text = "\n".join(remainder).strip()
    text = re.sub(r"\n{2,}", "\n", text).strip()
    return text[:300]


def get_priority(site):
    s = (site or "").lower()
    if any(k in s for k in STRATEGIC_KEYWORDS):
        return "Стратегические"
    if any(k in s for k in CAPRICIOUS_KEYWORDS):
        return "Капризные"
    return "Прочие"


def is_relevant(task):
    if task.get("completed"):
        return False
    name = (task.get("name") or "").upper()
    site = get_custom_field(task, "Site")
    return "[INCIDENT]" in name or bool(site)


def format_dt(iso):
    if not iso:
        return None
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ)
    return dt.strftime("%d.%m.%Y, %H:%M")


def days_open(iso, now):
    if not iso:
        return 0
    created = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ)
    return (now.date() - created.date()).days


def build_row(task, section, now):
    site = get_custom_field(task, "Site")
    return {
        "gid": task.get("gid"),
        "name": clean_name(task.get("name")),
        "site": site or "Без объекта",
        "description": extract_description(task.get("notes")),
        "assignee": assignee_name(task),
        "line": get_custom_field(task, "Done by") or "-",
        "section": section["name"],
        "sectionLabel": section["label"],
        "category": get_custom_field(task, "Category") or "-",
        "createdStr": format_dt(task.get("created_at")),
        "modifiedStr": format_dt(task.get("modified_at")),
        "daysOpen": days_open(task.get("created_at"), now),
        "url": task.get("permalink_url") or "",
        "priority": get_priority(site),
    }


def collect_rows():
    now = datetime.now(TZ)
    rows = []
    for section in ACTIVE_SECTIONS:
        tasks = fetch_section_tasks(section["gid"])
        for task in tasks:
            if is_relevant(task):
                rows.append(build_row(task, section, now))
        print(f"  {section['label']}: {len(tasks)} tasks fetched", flush=True)

    priority_order = {"Стратегические": 0, "Капризные": 1, "Прочие": 2}
    rows.sort(key=lambda r: (priority_order[r["priority"]], -r["daysOpen"]))
    return rows, now


PAGE_TEMPLATE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Активные тикеты — Support (снимок)</title>
<style>
__CSS__
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-title">
    <h1>Активные тикеты</h1>
    <span id="generated-at" class="muted"></span>
  </div>
</header>
<section id="summary" class="summary-cards"></section>
<section id="line-breakdown" class="line-breakdown"></section>
<section class="controls">
  <input id="search" type="search" placeholder="Поиск: объект, исполнитель, описание…" />
  <div id="priority-filter" class="chip-group"></div>
  <div id="line-filter" class="chip-group"></div>
</section>
<main>
  <div class="table-wrap" id="table-wrap">
    <table id="tickets-table">
      <thead>
        <tr>
          <th class="col-num">№</th>
          <th>Приоритет</th>
          <th>Объект</th>
          <th class="col-desc">Описание проблемы</th>
          <th>Исполнитель</th>
          <th>Линия</th>
          <th>Категория</th>
          <th>Секция</th>
          <th>Создан</th>
          <th>Обновлён</th>
          <th>Дней открыт</th>
          <th>Ссылка</th>
        </tr>
      </thead>
      <tbody id="tickets-tbody"></tbody>
    </table>
  </div>
</main>
<script>
  window.__REPORT__ = __DATA__;
</script>
<script>
__JS__
</script>
</body>
</html>
"""

CSS = """
:root {
  --bg: #f4f6f8; --surface: #ffffff; --text: #1a1f27; --muted: #6b7280; --border: #e3e6ea;
  --header-bg: #1F4E79; --header-text: #ffffff;
  --strategic: #FFE5CC; --strategic-text: #9a4b00;
  --capricious: #FFCCCC; --capricious-text: #a30000;
  --other: #F5F5F5; --other-text: #555555;
  --link: #0563C1; --overdue: #FF0000;
  --shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #14171c; --surface: #1c2129; --text: #e6e9ee; --muted: #9aa4b2; --border: #2a2f38;
    --strategic: #4a3419; --strategic-text: #ffbf7a;
    --capricious: #4a1f1f; --capricious-text: #ff9c9c;
    --other: #262b33; --other-text: #c3c8d0;
    --link: #7db4ff; --shadow: 0 1px 3px rgba(0,0,0,0.4);
  }
}
* { box-sizing: border-box; }
body { margin:0; font-family: -apple-system, "Segoe UI", Roboto, Arial, sans-serif; background: var(--bg); color: var(--text); min-height: 100vh; }
.topbar { display:flex; align-items:center; justify-content:space-between; padding:16px 24px; background: var(--header-bg); color: var(--header-text); flex-wrap:wrap; gap:8px; }
.topbar-title { display:flex; flex-direction:column; gap:2px; }
.topbar h1 { margin:0; font-size:20px; }
.topbar .muted { color:#cfe0ee; font-size:13px; }
.summary-cards { display:grid; grid-template-columns: repeat(auto-fit, minmax(140px,1fr)); gap:12px; padding:16px 24px 0; }
.card { background: var(--surface); border:1px solid var(--border); border-radius:10px; padding:14px 16px; box-shadow: var(--shadow); }
.card .value { font-size:26px; font-weight:700; }
.card .label { font-size:13px; color: var(--muted); margin-top:2px; }
.line-breakdown { display:flex; flex-wrap:wrap; gap:8px; padding:12px 24px 0; }
.line-pill { background: var(--surface); border:1px solid var(--border); border-radius:999px; padding:6px 14px; font-size:13px; box-shadow: var(--shadow); }
.line-pill b { margin-left:6px; }
.controls { display:flex; flex-wrap:wrap; gap:10px; align-items:center; padding:16px 24px; }
#search { flex:1 1 260px; padding:8px 12px; border-radius:8px; border:1px solid var(--border); background: var(--surface); color: var(--text); font-size:14px; }
.chip-group { display:flex; flex-wrap:wrap; gap:6px; }
.chip { border:1px solid var(--border); background: var(--surface); color: var(--text); border-radius:999px; padding:6px 12px; font-size:13px; cursor:pointer; }
.chip.active { background: var(--header-bg); color:#fff; border-color: var(--header-bg); }
main { padding:0 24px 40px; }
.table-wrap { background: var(--surface); border:1px solid var(--border); border-radius:10px; overflow:auto; box-shadow: var(--shadow); max-height:75vh; }
table { border-collapse:collapse; width:100%; font-size:13px; }
thead th { position:sticky; top:0; background: var(--header-bg); color: var(--header-text); text-align:left; padding:10px 12px; white-space:nowrap; z-index:1; }
tbody td { padding:8px 12px; border-bottom:1px solid var(--border); vertical-align:top; }
.col-num { width:40px; }
.col-desc { min-width:260px; max-width:340px; }
td.col-desc { white-space:pre-wrap; word-break:break-word; }
tr.priority-strategic td { background: var(--strategic); }
tr.priority-capricious td { background: var(--capricious); }
tr.priority-other td { background: var(--other); }
tr.overdue td:first-child { box-shadow: inset 3px 0 0 var(--overdue); }
.badge { display:inline-block; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:600; }
.priority-strategic .badge { color: var(--strategic-text); }
.priority-capricious .badge { color: var(--capricious-text); }
.priority-other .badge { color: var(--other-text); }
a.open-link { color: var(--link); text-decoration:underline; white-space:nowrap; }
.muted { color: var(--muted); }
"""

APP_JS = """
(function() {
  var data = window.__REPORT__;
  var PRIORITY_CLASS = {
    "Стратегические": "priority-strategic",
    "Капризные": "priority-capricious",
    "Прочие": "priority-other",
  };
  var state = { activePriority: "Все", activeLine: "Все", search: "" };

  document.getElementById("generated-at").textContent = "Снимок на: " + data.generatedAtStr;

  function filteredRows() {
    var q = state.search.trim().toLowerCase();
    return data.rows.filter(function(r) {
      if (state.activePriority !== "Все" && r.priority !== state.activePriority) return false;
      if (state.activeLine !== "Все" && r.sectionLabel !== state.activeLine) return false;
      if (!q) return true;
      return (
        r.site.toLowerCase().indexOf(q) !== -1 ||
        r.assignee.toLowerCase().indexOf(q) !== -1 ||
        r.description.toLowerCase().indexOf(q) !== -1 ||
        r.name.toLowerCase().indexOf(q) !== -1
      );
    });
  }

  function escapeHtml(value) {
    var div = document.createElement("div");
    div.textContent = value == null ? "" : String(value);
    return div.innerHTML;
  }

  function renderSummary() {
    var total = data.rows.length;
    var strategic = data.rows.filter(function(r){return r.priority === "Стратегические";}).length;
    var capricious = data.rows.filter(function(r){return r.priority === "Капризные";}).length;
    var other = data.rows.filter(function(r){return r.priority === "Прочие";}).length;
    document.getElementById("summary").innerHTML =
      '<div class="card"><div class="value">' + total + '</div><div class="label">Всего активных</div></div>' +
      '<div class="card"><div class="value">' + strategic + '</div><div class="label">Стратегические</div></div>' +
      '<div class="card"><div class="value">' + capricious + '</div><div class="label">Капризные</div></div>' +
      '<div class="card"><div class="value">' + other + '</div><div class="label">Прочие</div></div>';
  }

  function renderLineBreakdown() {
    document.getElementById("line-breakdown").innerHTML = data.sections.map(function(s) {
      var count = data.rows.filter(function(r){return r.section === s.name;}).length;
      return '<span class="line-pill">' + s.label + '<b>' + count + '</b></span>';
    }).join("");
  }

  function renderFilters() {
    var priorities = ["Все", "Стратегические", "Капризные", "Прочие"];
    var pf = document.getElementById("priority-filter");
    pf.innerHTML = priorities.map(function(p) {
      return '<button class="chip ' + (state.activePriority === p ? "active" : "") + '" data-priority="' + p + '">' + p + '</button>';
    }).join("");
    var lines = ["Все"].concat(data.sections.map(function(s){return s.label;}));
    var lf = document.getElementById("line-filter");
    lf.innerHTML = lines.map(function(l) {
      return '<button class="chip ' + (state.activeLine === l ? "active" : "") + '" data-line="' + l + '">' + l + '</button>';
    }).join("");
    pf.querySelectorAll("[data-priority]").forEach(function(btn) {
      btn.addEventListener("click", function() { state.activePriority = btn.dataset.priority; renderAll(); });
    });
    lf.querySelectorAll("[data-line]").forEach(function(btn) {
      btn.addEventListener("click", function() { state.activeLine = btn.dataset.line; renderAll(); });
    });
  }

  function renderTable() {
    var rows = filteredRows();
    document.getElementById("tickets-tbody").innerHTML = rows.map(function(r, i) {
      var priorityClass = PRIORITY_CLASS[r.priority] || "priority-other";
      var overdue = r.daysOpen > 30;
      return '<tr class="' + priorityClass + (overdue ? " overdue" : "") + '">' +
        '<td class="col-num">' + (i + 1) + '</td>' +
        '<td><span class="badge">' + escapeHtml(r.priority) + '</span></td>' +
        '<td>' + escapeHtml(r.site) + '</td>' +
        '<td class="col-desc">' + escapeHtml(r.description) + '</td>' +
        '<td>' + escapeHtml(r.assignee) + '</td>' +
        '<td>' + escapeHtml(r.line) + '</td>' +
        '<td>' + escapeHtml(r.category) + '</td>' +
        '<td>' + escapeHtml(r.sectionLabel) + '</td>' +
        '<td>' + escapeHtml(r.createdStr) + '</td>' +
        '<td>' + escapeHtml(r.modifiedStr) + '</td>' +
        '<td>' + r.daysOpen + '</td>' +
        '<td>' + (r.url ? '<a class="open-link" href="' + r.url + '" target="_blank" rel="noopener">Открыть →</a>' : "-") + '</td>' +
        '</tr>';
    }).join("");
  }

  function renderAll() {
    renderSummary();
    renderLineBreakdown();
    renderFilters();
    renderTable();
  }

  document.getElementById("search").addEventListener("input", function(e) {
    state.search = e.target.value;
    renderTable();
  });

  renderAll();
})();
"""


def build_html(rows, now):
    payload = {
        "generatedAtStr": now.strftime("%d.%m.%Y, %H:%M"),
        "sections": [{"name": s["name"], "label": s["label"]} for s in ACTIVE_SECTIONS],
        "rows": rows,
    }
    html = PAGE_TEMPLATE.replace("__CSS__", CSS)
    html = html.replace("__DATA__", json.dumps(payload, ensure_ascii=False))
    html = html.replace("__JS__", APP_JS)
    return html


def deploy_to_netlify(html):
    # Netlify's zip-upload deploy mishandles an archive containing exactly
    # one file: it serves the whole thing as text/plain at "/" instead of
    # recognizing index.html (confirmed empirically). A second file avoids
    # that path entirely.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.html", html)
        zf.writestr("robots.txt", "User-agent: *\nDisallow:\n")
    buf.seek(0)

    response = requests.post(
        f"https://api.netlify.com/api/v1/sites/{NETLIFY_SITE_ID}/deploys",
        headers={
            "Authorization": f"Bearer {NETLIFY_TOKEN}",
            "Content-Type": "application/zip",
        },
        data=buf.read(),
        timeout=120,
    )
    if not response.ok:
        raise PublishError(f"Netlify deploy error {response.status_code}: {response.text[:500]}")
    return response.json()


def main():
    if not ASANA_TOKEN:
        raise PublishError("ASANA_TOKEN is not set")
    if not NETLIFY_TOKEN or not NETLIFY_SITE_ID:
        raise PublishError("NETLIFY_TOKEN / NETLIFY_SITE_ID are not set")

    rows, now = collect_rows()
    print(f"Collected {len(rows)} open tickets across {len(ACTIVE_SECTIONS)} lines", flush=True)

    html = build_html(rows, now)
    result = deploy_to_netlify(html)
    print(f"Deployed. state={result.get('state')} url={result.get('ssl_url') or result.get('url')}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        raise
