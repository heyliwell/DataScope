"""Baseline rules and optional exact image detection. This engine depends on data values and Pillow, independent of the UI."""

from base64 import b64decode
from hashlib import sha256
from collections import defaultdict
from collections.abc import Iterable

import json
from .similarity import signature, similar_findings, has_mismatch
from .images import IMAGE_REASONS, ImageDecoder
from .models import ExtraRule, Finding, RuleCode, SourceRow

RULE_SET_VERSION = "1.0"
RULE_NAMES = {
    RuleCode.EMPTY_TEXT: "空文本",
    RuleCode.INVALID_IMAGE: "无效图片",
    RuleCode.DUPLICATE_ID: "重复 ID",
}
EXTRA_NAMES = {ExtraRule.DUPLICATE_IMAGE: "重复图片", ExtraRule.SIMILAR: "相似图片", ExtraRule.MANUAL: "人工标错"}
ALL_NAMES = RULE_NAMES | EXTRA_NAMES
TEXT_REASONS = {"NULL": "文本字段为空值。", "EMPTY": "文本是空字符串。", "WHITESPACE": "文本仅含空白。"}


def finding_message(finding: Finding) -> str:
    if finding.rule is RuleCode.EMPTY_TEXT:
        return TEXT_REASONS[finding.reason]
    if finding.rule is RuleCode.INVALID_IMAGE:
        return IMAGE_REASONS[finding.reason]
    if finding.rule is ExtraRule.MANUAL:
        return finding.reason
    if finding.rule is ExtraRule.DUPLICATE_IMAGE:
        rows = finding.reason.split("、")
        return "文件字节相同 · 源行 " + "、".join(rows[:6]) + (" 等" if len(rows) > 6 else "")
    if finding.rule == ExtraRule.SIMILAR:
        pairs = json.loads(finding.reason)
        refs = "、".join(str(pair[1]) for pair in pairs[:5])
        if has_mismatch(finding):
            return f"第 {pairs[0][1]} 行图片相近但文字不同，先核对标注。"
        return f"与第 {refs} 行等共 {len(pairs)} 张相近，请对比确认。" if len(pairs)>5 else f"与第 {refs} 行相近，请对比确认。"
    return "另有源行使用完全相同的 ID。"


class Rule:
    code: RuleCode

    def inspect(self, row: SourceRow) -> Finding | None:
        raise NotImplementedError

    def finish(self) -> Iterable[Finding]:
        return ()


class EmptyTextRule(Rule):
    code = RuleCode.EMPTY_TEXT

    def inspect(self, row: SourceRow) -> Finding | None:
        if row.text is None:
            return Finding(row.source_row, self.code, "NULL")
        if row.text == "":
            return Finding(row.source_row, self.code, "EMPTY")
        if not row.text.strip():
            return Finding(row.source_row, self.code, "WHITESPACE")
        return None


class InvalidImageRule(Rule):
    code = RuleCode.INVALID_IMAGE

    def __init__(self, decoder: ImageDecoder):
        self.decoder = decoder

    def inspect(self, row: SourceRow) -> Finding | None:
        reason = self.decoder.check(row.image_base64)
        return None if reason is None else Finding(row.source_row, self.code, reason)


class DuplicateIdRule(Rule):
    code = RuleCode.DUPLICATE_ID

    def __init__(self):
        self.rows_by_id: dict[str, list[int]] = defaultdict(list)

    def inspect(self, row: SourceRow) -> None:
        self.rows_by_id[row.sample_id].append(row.source_row)

    def finish(self) -> Iterable[Finding]:
        for group in self.rows_by_id.values():
            if len(group) > 1:
                for source_row in group:
                    yield Finding(source_row, self.code, "EXACT_MATCH")


class CheckEngine:
    def __init__(self, decoder: ImageDecoder):
        self.decoder = decoder

    def evaluate(self, rows: Iterable[SourceRow], exact_images: bool = False, similar: bool = False) -> tuple[int, tuple[Finding, ...]]:
        rules = (EmptyTextRule(), InvalidImageRule(self.decoder), DuplicateIdRule())
        groups = defaultdict(list)
        signatures = {}
        labels = {}
        findings = []
        checked = 0
        for row in rows:
            checked += 1
            for rule in rules:
                finding = rule.inspect(row)
                if finding is not None:
                    findings.append(finding)
                elif (exact_images or similar) and rule.code is RuleCode.INVALID_IMAGE:
                    payload = b64decode(row.image_base64)
                    key = sha256(payload).digest()
                    if similar:
                        labels[row.source_row] = sha256((row.text or "").strip().encode("utf8")).digest()
                    if similar and key not in signatures:
                        signatures[key] = signature(payload)
                    groups[key].append(row.source_row)
        findings.extend(similar_findings(groups, signatures, labels))
        for members in groups.values():
            if len(members) > 1:
                label = "、".join(map(str, members))
                findings.extend(Finding(i, ExtraRule.DUPLICATE_IMAGE, label) for i in members)
        for rule in rules:
            findings.extend(rule.finish())
        return checked, tuple(sorted(findings, key=lambda item: (item.source_row, item.rule)))
