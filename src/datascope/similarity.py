"""Perceptual image matching: direct neighbours only, never a deletion rule."""
from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO
import json

from PIL import Image, ImageOps

from .models import ExtraRule, Finding

MAX_BITS = 6
MAX_CHANNEL = 18


@dataclass(frozen=True, slots=True)
class Signature:
    bits: int
    rgb: bytes
    ratio: float


def signature(payload: bytes) -> Signature:
    """Call only after the bounded image decoder accepts the file."""
    with Image.open(BytesIO(payload)) as original:
        im = ImageOps.exif_transpose(original).convert("RGBA")
        matte = Image.new("RGB", im.size, "white")
        matte.paste(im, mask=im.getchannel("A"))
        grid = matte.convert("L").resize((9, 8), Image.Resampling.LANCZOS).tobytes()
        bits = sum((grid[k] > grid[k+1]) << (k - k//9) for k in range(72) if k % 9 < 8)
        return Signature(bits, matte.resize((8, 8), Image.Resampling.BOX).tobytes(), im.width / im.height)


def distance(a, b):
    changed = (a.bits ^ b.bits).bit_count()
    if changed > MAX_BITS or max(a.ratio, b.ratio) > min(a.ratio, b.ratio) * 1.05:
        return None
    if sum(abs(x-y) for x, y in zip(a.rgb, b.rgb)) > MAX_CHANNEL * len(a.rgb):
        return None
    return changed


def similar_findings(groups, signatures, labels):
    neighbours = defaultdict(list)
    keys = list(signatures)
    for i, key in enumerate(keys):
        for other in keys[:i]:
            score = distance(signatures[key], signatures[other])
            if score is not None:
                for left in groups[key]:
                    for right in groups[other]:
                        mismatch = int(labels[left] != labels[right])
                        neighbours[left].append((score, right, mismatch))
                        neighbours[right].append((score, left, mismatch))
    for row, pairs in neighbours.items():
        yield Finding(row, ExtraRule.SIMILAR, json.dumps(sorted(pairs, key=lambda p: (-p[2], p[0], p[1])), separators=(",", ":")))


def peers(issue):
    """Pairs of (source row, dHash distance); None means identical file bytes."""
    if not issue:
        return []
    matches = []
    for f in issue.findings:
        if f.rule == ExtraRule.DUPLICATE_IMAGE:
            matches.extend((int(i), None) for i in f.reason.split(" ")[0].split("、")
                           if int(i) != issue.source_row)
        if f.rule == ExtraRule.SIMILAR:
            matches.extend((row, score) for score, row, *_ in json.loads(f.reason))
    return matches


def has_mismatch(finding):
    return finding.rule == ExtraRule.SIMILAR and any(
        len(pair) > 2 and pair[2] for pair in json.loads(finding.reason)
    )


def preview_pairs(issues, exclusions):
    """Count direct relationships by export outcome, independent of table filtering."""
    excluded = {row for row, _ in exclusions}
    counts = [0, 0, 0]
    examples = [[], [], []]
    for issue in issues:
        left = issue.source_row
        for right, _ in peers(issue):
            if left >= right:
                continue
            index = (left in excluded) + (right in excluded)
            counts[index] += 1
            if len(examples[index]) < 3:
                examples[index].append(f"{left} / {right}")
    if not sum(counts):
        return ""
    lines = []
    for i, label in [(0, "两张都保留"), (2, "两张都排除"), (1, "保留其中一张")]:
        if counts[i]:
            lines.append(f"{label} {counts[i]} 对（行号 " + "、".join(examples[i]) +
                         (" 等" if counts[i] > 3 else "") + "）")
    return "\n".join(lines)
