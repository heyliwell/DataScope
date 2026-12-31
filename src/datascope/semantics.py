"""Offline CLIP ranking against the dataset's own candidate texts."""
import base64
from io import BytesIO
from pathlib import Path
import re
from PIL import Image, ImageOps
from .images import ImageDecoder

import os

MODELS = Path(os.environ.get("DATASCOPE_CLIP_DIR") or Path(__file__).resolve().parents[2]/".runtime"/"clip")
ALIASES = dict(zip("狗 犬 猫 宠物 食物 美食 汽车 飞机 船 花 马 鸟 树 森林 披萨 公路 住宅".split(),
                   "dog dog cat pet food food car airplane ship flower horse bird tree forest pizza highway residential".split()))


def english(text):
    s = (text or "").split("·")[-1].strip().lower()
    s = ALIASES.get(s, s)
    return s if s.isascii() and re.search("[a-z]", s) else ""


def rank(rows):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(MODELS/"tokenizer.json")).compile()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    def session(name):
        return ort.InferenceSession(str(MODELS/f"{name}_model_quantized.onnx"), opts,
                                    providers=["CPUExecutionProvider"])
    def vector(model, **inputs):
        x = model.run(None, inputs)[0][0]
        return x/max(np.linalg.norm(x), 1e-8)

    texts = session("text")
    labels = {}
    embeddings = []
    for row in rows:
        key = english(row.text)
        if not key or key in labels:
            continue
        prompt = "a photo of a "+key if len(key.split()) <= 3 else key
        ids = tokenizer.encode(prompt).ids
        if len(ids) <= 77:
            labels[key] = len(embeddings)
            embeddings.append(vector(texts,input_ids=np.array([ids], dtype=np.int64)))
    if len(labels)<2:
        raise ValueError("至少需要两种英文标签或英文描述。双语可写成「食物 · food」。")
    candidates = list(labels)
    matrix = np.stack(embeddings)
    vision = session("vision")
    result = []
    for row in rows:
        target = labels.get(english(row.text))
        if (target is None and (row.text or "").strip()) or ImageDecoder().check(row.image_base64):
            continue
        with Image.open(BytesIO(base64.b64decode(row.image_base64))) as im:
            rgb = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (224,224),Image.Resampling.BICUBIC)
        pixels = (np.asarray(rgb)/255-[.48145466,.4578275,.40821073])/[.26862954,.26130258,.27577711]
        scores = matrix @ vector(vision,pixel_values=pixels.transpose(2,0,1)[None].astype("float32"))
        best = int(scores.argmax())
        if target is None:
            result.append((None,row.source_row,candidates[best],None,float(scores[best])))
            continue
        result.append((float(scores[best]-scores[target]),row.source_row,candidates[best],
                       float(scores[target]),float(scores[best])))
    return sorted(result,key=lambda item: (item[0] is not None, -(item[0] or 0)))



def suggestions(rows, scores):
    # Reuse the dataset spelling, including bilingual prefixes.
    names = {}
    for row in rows:
        if row.text and row.text.strip():
            names.setdefault(english(row.text), row.text.strip())
    return {n: names[key] for gap, n, key, _, _ in scores
            if gap is None or gap >= 0.02}
