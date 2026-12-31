"""Local catalog, bounded gallery and source-row search."""
from pathlib import Path
from .editing import pending_edits
from .check_engine import ALL_NAMES
from .models import ReviewState

DEMO = Path(__file__).resolve().parents[2] / "demo"
CATALOG = [
    ("practice", "综合修复练习", "200 行 · 含人为异常", "sample-practice"),
    ("apple", "红苹果", "24 行 · 合成插画", "sample-apple"),
    ("car", "蓝色汽车", "24 行 · 合成插画", "sample-car"),
    ("mosaic", "几何拼花", "36 行 · 合成图案", "sample-mosaic"),
    ("stripes", "拼花变体", "48 行 · 合成图案", "sample-stripes"),
    ("grid", "拼花质检", "128 行 · 含人为异常", "grid-practice"),
    ("compare", "相似图标注冲突", "12 行 · 含人为异常", "grid-compare"),
    ("leakage", "跨集合泄漏", "60 + 24 行 · 练习", None),
]
STATES = {ReviewState.RETAINED:"保留",ReviewState.EXCLUDED:"排除",ReviewState.PENDING:"待定"}
OPTIONS = ["全部记录","正常","异常","有修改记录",*STATES.values(), *ALL_NAMES.values()]


def page(ws, scan, keyword, choice, number, size):
    issues = {r.source_row:r for r in ws.repository.get_issues(scan.scan_id)}
    trail = {}
    for event in ws.repository.changes(scan.scan_id):
        trail.setdefault(event["source_row"], []).append(event)
    changed = {i for i, items in trail.items() if pending_edits(items)}
    query = keyword.strip().casefold()
    found = []
    for row in ws.parquet.iter_rows(scan.dataset):
        i = row.source_row
        issue = issues.get(i)
        tags = ["异常",STATES[issue.state],*(ALL_NAMES[f.rule] for f in issue.findings)] if issue else ["正常"]
        if i in trail:
            tags.append("有修改记录")
        if choice != "全部记录" and choice not in tags:
            continue
        if query and query not in row.sample_id.casefold() and query not in (row.text or "").casefold():
            continue
        status = STATES[issue.state] if issue else ("已修正" if i in changed else "正常")
        found.append((i,row.sample_id[:64],(row.text or "").strip()[:90],status,
                      "、".join(ALL_NAMES[f.rule] for f in issue.findings) if issue else "—"))
    last = max(0,(len(found)-1)//size)
    number = max(0,min(number,last))
    subset = found[number*size:(number+1)*size]
    thumbs = {}
    if size == 8 and subset:
        wanted = {r[0] for r in subset}
        for row in ws.parquet.iter_rows(scan.dataset):
            if row.source_row in wanted:
                thumbs[row.source_row] = ws.checker.decoder.thumbnail(row.image_base64)[0]
            if len(thumbs)==len(wanted):
                break
    return len(found),number,last,subset,thumbs
