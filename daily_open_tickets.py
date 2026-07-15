import os
import re
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


ASANA_TOKEN = os.getenv("ASANA_TOKEN")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

TZ = ZoneInfo("Asia/Almaty")

PROJECT_ID = "1209269161730390"
ASANA_BASE_URL = "https://app.asana.com/api/1.0"

# Active sections (name -> gid), confirmed via
# GET /projects/{PROJECT_ID}/sections?opt_fields=gid,name
ACTIVE_SECTIONS = {
    "Line - 1": "1209269161730393",
    "Line - 2": "1209269161730394",
    "Line 3 (Инженеры)": "1216229169480428",
    "Line 3 (DEV)": "1209269161730395",
    "Line 3 (Infra)": "1216338066426884",
}
SECTION_GID_TO_NAME = {gid: name for name, gid in ACTIVE_SECTIONS.items()}

# Order + short labels used on the "Сводка" sheet.
SECTION_SUMMARY_ORDER = [
    ("Line - 1", "Line-1"),
    ("Line - 2", "Line-2"),
    ("Line 3 (Инженеры)", "Line-3 Инженеры"),
    ("Line 3 (DEV)", "Line-3 DEV"),
    ("Line 3 (Infra)", "Line-3 Infra"),
]

# Order + labels used in the Telegram message.
SECTION_TELEGRAM_ORDER = [
    ("Line - 1", "Line-1"),
    ("Line - 2", "Line-2"),
    ("Line 3 (Инженеры)", "Line-3 (Инженеры)"),
    ("Line 3 (DEV)", "Line-3 (DEV)"),
    ("Line 3 (Infra)", "Line-3 (Infra)"),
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

PRIORITY_ORDER = {"Стратегические": 0, "Капризные": 1, "Прочие": 2}

HEADER_FILL = "1F4E79"
PRIORITY_FILL = {
    "Стратегические": "FFE5CC",
    "Капризные": "FFCCCC",
    "Прочие": "F5F5F5",
}
OVERDUE_DAYS = 30
OVERDUE_BORDER_COLOR = "FF0000"

COLUMNS = [
    ("№", 5),
    ("Приоритет", 14),
    ("Объект", 28),
    ("Описание проблемы", 45),
    ("Исполнитель", 20),
    ("Линия", 10),
    ("Категория", 18),
    ("Дата создания", 14),
    ("Дней открыт", 12),
    ("Ссылка", 12),
]

TASK_FIELDS = ",".join([
    "gid",
    "name",
    "completed",
    "assignee.name",
    "permalink_url",
    "memberships.section.gid",
    "memberships.section.name",
    "custom_fields.name",
    "custom_fields.display_value",
    "notes",
    "created_at",
])

DIVIDER_RE = re.compile(r"^-{3,}\s*$")
SKIP_LINE_RE = re.compile(r"^(Ticket ID:|Создано пользователем:|Parking ip:|https?://)", re.IGNORECASE)


class ReportError(Exception):
    pass


def require_env():
    missing = [name for name, value in (
        ("ASANA_TOKEN", ASANA_TOKEN),
        ("TELEGRAM_TOKEN", TELEGRAM_TOKEN),
        ("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID),
    ) if not value]
    if missing:
        raise ReportError(f"Missing env variables: {', '.join(missing)}")


def asana_get(path, params=None):
    response = requests.get(
        f"{ASANA_BASE_URL}{path}",
        headers={"Authorization": f"Bearer {ASANA_TOKEN}"},
        params=params,
        timeout=60,
    )
    if not response.ok:
        raise ReportError(f"Asana API error {response.status_code}: {response.text[:1000]}")
    return response.json()


def fetch_all_tasks():
    tasks = []
    params = {"limit": 100, "opt_fields": TASK_FIELDS}
    while True:
        payload = asana_get(f"/projects/{PROJECT_ID}/tasks", params=params)
        tasks.extend(payload.get("data", []))
        offset = (payload.get("next_page") or {}).get("offset")
        if not offset:
            break
        params["offset"] = offset
    return tasks


def get_custom_field(task, field_name):
    for field in task.get("custom_fields") or []:
        if (field.get("name") or "").strip().lower() == field_name.lower():
            value = field.get("display_value")
            return (value or "").strip()
    return ""


def task_section_name(task):
    for membership in task.get("memberships") or []:
        gid = (membership.get("section") or {}).get("gid")
        if gid in SECTION_GID_TO_NAME:
            return SECTION_GID_TO_NAME[gid]
    return None


def clean_name(name):
    name = name or ""
    if name.upper().startswith("[INCIDENT]"):
        name = name[len("[INCIDENT]"):].lstrip()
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


def parse_asana_dt(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(TZ)


def get_priority(site):
    site_lower = (site or "").lower()
    if any(keyword in site_lower for keyword in STRATEGIC_KEYWORDS):
        return "Стратегические"
    if any(keyword in site_lower for keyword in CAPRICIOUS_KEYWORDS):
        return "Капризные"
    return "Прочие"


def is_relevant(task):
    if bool(task.get("completed")):
        return False
    if task_section_name(task) is None:
        return False
    name = (task.get("name") or "").upper()
    site = get_custom_field(task, "Site")
    return "[INCIDENT]" in name or bool(site)


def build_row(task, today):
    site = get_custom_field(task, "Site")
    created_at = parse_asana_dt(task.get("created_at"))
    days_open = (today - created_at.date()).days if created_at else 0

    return {
        "name": clean_name(task.get("name")),
        "site": site or "Без объекта",
        "description": extract_description(task.get("notes")),
        "assignee": assignee_name(task),
        "line": get_custom_field(task, "Done by") or "-",
        "section": task_section_name(task),
        "category": get_custom_field(task, "Category") or "-",
        "created_str": created_at.strftime("%d.%m.%Y") if created_at else "-",
        "days_open": days_open,
        "url": task.get("permalink_url") or "",
        "priority": get_priority(site),
    }


def collect_rows():
    today = datetime.now(TZ).date()
    tasks = fetch_all_tasks()
    rows = [build_row(task, today) for task in tasks if is_relevant(task)]
    rows.sort(key=lambda r: (PRIORITY_ORDER[r["priority"]], -r["days_open"]))
    return rows


def style_header(ws, row_idx, headers):
    fill = PatternFill(fill_type="solid", start_color=HEADER_FILL, end_color=HEADER_FILL)
    font = Font(color="FFFFFF", bold=True)
    ws.row_dimensions[row_idx].height = 30
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=col_idx, value=header)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center")


def build_tickets_sheet(wb, rows):
    ws = wb.active
    ws.title = "Активные тикеты"

    headers = [name for name, _ in COLUMNS]
    style_header(ws, 1, headers)
    for col_idx, (_, width) in enumerate(COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    overdue_border = Border(left=Side(style="thick", color=OVERDUE_BORDER_COLOR))
    description_alignment = Alignment(wrap_text=True, vertical="top")
    link_font = Font(color="0563C1", underline="single")

    for i, row in enumerate(rows, start=1):
        row_idx = i + 1
        fill = PatternFill(
            fill_type="solid",
            start_color=PRIORITY_FILL[row["priority"]],
            end_color=PRIORITY_FILL[row["priority"]],
        )

        values = [
            i,
            row["priority"],
            row["site"],
            row["description"],
            row["assignee"],
            row["line"],
            row["category"],
            row["created_str"],
            row["days_open"],
        ]
        for col_idx, value in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.fill = fill

        description_cell = ws.cell(row=row_idx, column=4)
        description_cell.alignment = description_alignment

        link_cell = ws.cell(row=row_idx, column=10, value="Открыть →")
        link_cell.fill = fill
        if row["url"]:
            link_cell.hyperlink = row["url"]
            link_cell.font = link_font

        if row["days_open"] > OVERDUE_DAYS:
            ws.cell(row=row_idx, column=1).border = overdue_border

    last_row = len(rows) + 1
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:J{last_row}"


def build_summary_sheet(wb, rows):
    ws = wb.create_sheet("Сводка")

    def counts_for(predicate):
        subset = [r for r in rows if predicate(r)]
        return {
            "Стратегические": sum(1 for r in subset if r["priority"] == "Стратегические"),
            "Капризные": sum(1 for r in subset if r["priority"] == "Капризные"),
            "Прочие": sum(1 for r in subset if r["priority"] == "Прочие"),
            "Итого": len(subset),
        }

    row_idx = 1
    style_header(ws, row_idx, ["Линия", "Стратегических", "Капризных", "Прочих", "Итого"])
    row_idx += 1

    totals = {"Стратегические": 0, "Капризные": 0, "Прочие": 0, "Итого": 0}
    for section_name, label in SECTION_SUMMARY_ORDER:
        section_counts = counts_for(lambda r, s=section_name: r["section"] == s)
        ws.append([
            label,
            section_counts["Стратегические"],
            section_counts["Капризные"],
            section_counts["Прочие"],
            section_counts["Итого"],
        ])
        for key in totals:
            totals[key] += section_counts[key]
        row_idx += 1

    ws.append(["ИТОГО", totals["Стратегические"], totals["Капризные"], totals["Прочие"], totals["Итого"]])
    row_idx += 1

    row_idx += 1  # blank separator row
    style_header(ws, row_idx, ["Исполнитель", "Стратегических", "Капризных", "Прочих", "Итого"])
    row_idx += 1

    assignees = sorted({r["assignee"] for r in rows})
    assignee_rows = []
    for assignee in assignees:
        assignee_counts = counts_for(lambda r, a=assignee: r["assignee"] == a)
        assignee_rows.append((assignee, assignee_counts))
    assignee_rows.sort(key=lambda item: item[1]["Итого"], reverse=True)

    grand_totals = {"Стратегические": 0, "Капризные": 0, "Прочие": 0, "Итого": 0}
    for assignee, assignee_counts in assignee_rows:
        ws.append([
            assignee,
            assignee_counts["Стратегические"],
            assignee_counts["Капризные"],
            assignee_counts["Прочие"],
            assignee_counts["Итого"],
        ])
        for key in grand_totals:
            grand_totals[key] += assignee_counts[key]

    ws.append([
        "ИТОГО",
        grand_totals["Стратегические"],
        grand_totals["Капризные"],
        grand_totals["Прочие"],
        grand_totals["Итого"],
    ])

    for col_idx in range(1, 6):
        ws.column_dimensions[get_column_letter(col_idx)].width = 20


def build_excel(rows, filename):
    wb = Workbook()
    build_tickets_sheet(wb, rows)
    build_summary_sheet(wb, rows)
    wb.save(filename)


def build_telegram_message(rows, today):
    total = len(rows)
    strategic = sum(1 for r in rows if r["priority"] == "Стратегические")
    capricious = sum(1 for r in rows if r["priority"] == "Капризные")
    other = sum(1 for r in rows if r["priority"] == "Прочие")

    lines = []
    lines.append("📋 Ежедневный отчёт по активным тикетам")
    lines.append(f"🗓 {today.strftime('%d.%m.%Y')}")
    lines.append("")
    lines.append(f"📊 Итого активных тикетов: {total}")
    lines.append(f"🔴 Стратегические: {strategic}")
    lines.append(f"🟠 Капризные: {capricious}")
    lines.append(f"⚪ Прочие: {other}")
    lines.append("")
    lines.append("По линиям:")
    for section_name, label in SECTION_TELEGRAM_ORDER:
        count = sum(1 for r in rows if r["section"] == section_name)
        lines.append(f"- {label}: {count}")
    lines.append("")
    lines.append("Топ-5 исполнителей:")

    assignee_counts = {}
    for r in rows:
        assignee_counts[r["assignee"]] = assignee_counts.get(r["assignee"], 0) + 1
    top_assignees = sorted(assignee_counts.items(), key=lambda item: item[1], reverse=True)[:5]
    for name, count in top_assignees:
        lines.append(f"- {name}: {count} тикетов")

    return "\n".join(lines)


def telegram_send_message(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    response = requests.post(
        url,
        json={"chat_id": TELEGRAM_CHAT_ID, "text": message, "disable_web_page_preview": True},
        timeout=60,
    )
    if not response.ok:
        raise ReportError(f"Telegram sendMessage error {response.status_code}: {response.text[:1000]}")


def telegram_send_document(filepath):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendDocument"
    with open(filepath, "rb") as f:
        response = requests.post(
            url,
            data={"chat_id": TELEGRAM_CHAT_ID},
            files={"document": (os.path.basename(filepath), f)},
            timeout=120,
        )
    if not response.ok:
        raise ReportError(f"Telegram sendDocument error {response.status_code}: {response.text[:1000]}")


def main():
    require_env()

    now = datetime.now(TZ)
    today = now.date()

    rows = collect_rows()
    filename = f"daily_open_tickets_{now.strftime('%d-%m-%Y')}.xlsx"
    build_excel(rows, filename)

    message = build_telegram_message(rows, today)
    print(message, flush=True)

    telegram_send_message(message)
    telegram_send_document(filename)
    print(f"\nTelegram report sent. Excel file: {filename}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        raise
