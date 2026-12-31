"""Offline, script-free review report. Do not embed source images or source text."""
from collections import Counter
from html import escape

from .check_engine import ALL_NAMES, finding_message
from .models import ExtraRule, RuleCode, ReviewState

STATES = {ReviewState.EXCLUDED: "排除", ReviewState.PENDING: "待定", ReviewState.RETAINED: "保留"}


def render_report(plan, issues, audit=None):
    counts = Counter(f.rule for row in issues for f in row.findings)
    total = plan.source_rows
    normal = total - len(issues)
    categories = list(RuleCode)
    if plan.scan.rule_set_version in ("2.0","3.0"):
        categories.append(ExtraRule.DUPLICATE_IMAGE)
    if plan.scan.rule_set_version == "3.0":
        categories.append(ExtraRule.SIMILAR)
    categories.append(ExtraRule.MANUAL)
    peak = max(counts.values(), default=1)
    bars = "".join(f'<div class="bar">{ALL_NAMES[k]}<span><i style="width:{counts[k]/peak:.2%}"></i></span>'
                   f'<b>{counts[k]}</b></div>' for k in categories)
    records = []
    for row in issues:
        detail = "<br>".join(ALL_NAMES[f.rule] + " · " + escape(finding_message(f)) for f in row.findings)
        records.append(f'<tr><td>{row.source_row}</td><td>{detail}</td><td class="{row.state}">'
                       f'{STATES[row.state]}</td><td>{escape(row.reason or "—")}</td></tr>')
    forecast = ""
    comparison = ""
    if audit and "quality" in audit:
        stats = audit["quality"]
        changes = []
        for change in audit.get("changes", []):
            diff = "<br>".join(escape(f"{name}：{values[0]} → {values[1]}")
                                for name, values in change["delta"].items())
            changes.append(f'<tr><td>{change["source_row"]}</td><td>{diff}</td>'
                           f'<td>#{change["scan_id"]}</td><td>{escape(change["reason"])}</td></tr>')
        comparison = f"""<section><h2>清洗前后 · 同规则重新检查</h2>
        <table><tr><th>阶段</th><th>行数</th><th>异常行</th><th>正常占比</th></tr>"""
        for label, key in [("原始", "original"), ("修正后", "current"), ("输出", "output")]:
            count, bad = stats[key]
            percent = f"{(count-bad)/count:.1%}" if count else "—"
            comparison += f"<tr><td>{label}</td><td>{count}</td><td>{bad}</td><td>{percent}</td></tr>"
        comparison += "</table><small>只计算自动规则。人工标错另列在复核记录中。零行输出不计算占比。</small></section>"
        if changes:
            comparison += ("<section><h2>修改记录</h2><table><tr><th>源行</th><th>修改前 → 修改后</th>"
                           "<th>版本</th><th>修改原因</th></tr>" + "".join(changes) + "</table></section>")
    if plan.pair_preview:
        forecast = ("<section><h2>重复与相似图片去向</h2>" + escape(plan.pair_preview).replace("\n", "<br>")
                    + "<p>按直接匹配的图片对统计。同一行可能出现多次，待定计入保留。</p></section>")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>DataScope · 图文质量审计</title>
<style>
body{{background:#eef4f7;color:#16334b;font:16px/1.6 "Microsoft YaHei",sans-serif;margin:auto;max-width:1040px}}
header,section{{padding:24px 4%;background:white;margin:16px;border-radius:14px;overflow-wrap:anywhere}}
header{{background:#112e46;color:white}} h1,h2,p{{margin:6px 0}} header b{{color:#72e3cc}}
.flex{{display:flex;align-items:center;gap:6%;flex-wrap:wrap}} article{{flex:1;min-width:240px}}
strong{{font-size:36px;color:#08766d}} .bar{{display:grid;grid-template-columns:86px auto 40px;gap:10px;align-items:center}}
span,i{{display:block;height:11px;border-radius:12px;background:#edf2f6}}i{{background:#14867f}}
table{{width:100%;border-collapse:collapse;table-layout:fixed}} th,td{{padding:10px 5px;border-bottom:1px solid #dce7ef;text-align:left}}
th:first-child,th:nth-child(3){{width:12%}} .excluded{{color:#b04421}} .retained{{color:#08766d}}
small{{color:#496277}} @media print{{header{{background:white;color:black}}tr{{break-inside:avoid}}}}
</style><header><b>DataScope　 /　图文质量审计　 #{plan.scan.scan_id}</b>
<h1>{escape(plan.scan.dataset.source_file)}</h1>检查完成于 {escape(plan.scan.completed_at)}　规则版本 {plan.scan.rule_set_version}</header>
<section class="flex"><article>源数据 → 清洗副本<br><strong>{total} → {plan.retained_rows} 行</strong>
<p>排除 {plan.excluded_rows} 行，待定 {plan.pending_rows} 行计入副本</p>
<p>正常 {normal} 行（{normal/total:.1%}） · 异常 {len(issues)} 行</p>
<small>含人工标错。每行可有多项问题，未标错不代表语义正确。</small></article>
<article><h2>问题分布 · {sum(counts.values())} 项</h2>{bars}</article></section>
{comparison}{forecast}<section><h2>复核记录</h2><table><thead><tr><th>源行</th><th>发现依据</th><th>决定</th><th>排除理由</th></tr></thead>
<tbody>{''.join(records) or '<tr><td colspan="4">无异常记录</td></tr>'}</tbody></table></section>
<section><small>来源 SHA-256　{(audit or {}).get("source_sha256",plan.scan.dataset.source_sha256)}<br>导出编号　{plan.export_id}</small></section></html>"""
