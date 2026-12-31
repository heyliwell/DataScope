"""Read-only analytics and transactional review shortcuts."""
from collections import Counter
from io import BytesIO
import base64
from PIL import Image
from .editing import detect
from .images import ImageDecoder
from .models import ReviewState, ExtraRule
from .similarity import peers

RULES = dict(EMPTY_TEXT="空文本", INVALID_IMAGE="无效图片", DUPLICATE_ID="重复 ID",
             DUPLICATE_IMAGE="重复图片", SIMILAR="相似图片")


def profile(rows):
    widths, lengths, formats, shapes = (Counter() for _ in range(4))
    sizes = {}
    for row in rows:
        n = len((row.text or "").strip())
        lengths["空白" if not n else "1–10" if n<=10 else "11–50" if n<=50 else "51+"] += 1
        if ImageDecoder().check(row.image_base64):
            continue
        with Image.open(BytesIO(base64.b64decode(row.image_base64))) as im:
            w,h = im.size
            sizes[row.source_row] = w,h
            widths["≤256" if max(w,h)<=256 else "257–512" if max(w,h)<=512 else "513+"] += 1
            formats[im.format] += 1
            shapes["横图" if w>h else "竖图" if h>w else "方图"] += 1
    return sizes, (widths,lengths,formats,shapes)


def stages(ws, scan):
    sid = scan.scan_id
    repo = ws.repository
    edits = repo.changes(sid)
    original = repo.open_scan(edits[0]["parent_id"]) if edits else scan
    issues = repo.get_issues(sid)
    excluded = {i.source_row for i in issues if i.state==ReviewState.EXCLUDED}
    rows = list(ws.parquet.iter_rows(scan.dataset))
    count, output = detect((r for r in rows if r.source_row not in excluded), scan.rule_set_version)
    def findings(s):
        return [f for issue in repo.get_issues(s.scan_id) for f in issue.findings if f.rule!=ExtraRule.MANUAL]
    def stats(n, items):
        bad = len({i.source_row for i in items})
        return [n,bad,*(Counter(f.rule for f in items)[k] for k in RULES)]
    return [stats(original.dataset.source_rows, findings(original)),stats(len(rows),findings(scan)),
            stats(count,output)], profile(rows)[1], len(edits)


def groups(rows, issues):
    sizes,_ = profile(rows)
    labels = {r.source_row:(r.text or "").strip() for r in rows}
    seen = set()
    for issue in issues:
        matches = peers(issue)
        if not matches:
            continue
        members = tuple(sorted({issue.source_row,*(n for n,_ in matches)}))
        if members in seen:
            continue
        seen.add(members)
        def quality(n):
            w,h = sizes[n]
            return bool(labels[n]), w*h, -n
        yield sorted(members,key=quality,reverse=True), sizes, len({labels[n] for n in members})>1


def batch(repo, sid, decisions, expected=None):
    current = {i.source_row:(i.state,i.reason,i.updated_at) for i in repo.get_issues(sid)}
    before = []
    for n,state,reason in decisions:
        if n not in current or (expected and current[n]!=expected[n]):
            raise ValueError("复核记录已变化，请刷新后重试。")
        if state not in ReviewState or (state==ReviewState.EXCLUDED and not (reason or "").strip()):
            raise ValueError("排除需要填写理由。")
        before.append((n,*current[n][:2]))
    repo.save_pair(sid,decisions)
    after = {i.source_row:(i.state,i.reason,i.updated_at) for i in repo.get_issues(sid)}
    return before,after



def distribution_hint(a, total_a, b, total_b):
    """Compare exact counts before rounding display percentages (FR-022)."""
    if not a:
        return "训练缺失"
    if not b:
        return "测试缺失"
    if 5 * abs(a * total_b - b * total_a) >= total_a * total_b:
        return "差异较大"
    return ""
