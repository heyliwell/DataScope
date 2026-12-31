"""Build local examples from geometric primitives without network or external images."""
from base64 import b64encode
from io import BytesIO
from pathlib import Path
import csv
import json
import random

from PIL import Image, ImageDraw
import pyarrow as pa
import pyarrow.parquet as pq

OUT = Path(__file__).resolve().parents[1] / "demo"
COLORS = ["#0b3850", "#17a99d", "#faad58", "#e75e52", "#fff1cc", "#3375b0"]


def pattern(seed):
    rng = random.Random(seed)
    image = Image.new("RGB", (240, 160), rng.choice(COLORS))
    draw = ImageDraw.Draw(image)
    for y in range(0, 160, 40):
        for x in range(0, 240, 40):
            box = (x, y, x+39, y+39)
            draw.rectangle(box, rng.choice(COLORS))
            if rng.random() < .5:
                draw.pieslice((x-40, y-40, x+39, y+39), 0, 90, rng.choice(COLORS))
            else:
                draw.ellipse((x+4, y+4, x+35, y+35), rng.choice(COLORS))
    return image


def icon(i, apple):
    im = Image.new("RGB", (240, 160), ["#fff4de", "#eaf0f9", "#faf8eb"][i % 3])
    d = ImageDraw.Draw(im)
    x = 120 + (i * 17 % 39) - 19
    if apple:
        d.line((x, 54, x+6, 16), "#744229", 6)
        d.ellipse((x-31, 12, x, 30), "#3b9251")
        for a in (x-18, x+18):
            d.ellipse((a-37, 35, a+37, 137), "#da3031")
        d.ellipse((x-36, 48, x-21, 70), "#ffc0a3")
    else:
        d.polygon([(x-64, 85), (x-36, 40), (x+33, 40), (x+63, 85)], "#1762b5")
        d.polygon([(x-50, 76), (x-32, 47), (x+28, 47), (x+48, 76)], "#bce6fa")
        d.line((x, 46, x, 80), "#1762b5", 5)
        d.rounded_rectangle((x-91, 76, x+91, 118), 13, "#1762b5")
        for a in (x-55, x+55):
            d.ellipse((a-18, 96, a+18, 132), "#152741")
            d.ellipse((a-8, 106, a+8, 122), "#bac6cd")
    return im


def encode(im, mode="exact"):
    buf = BytesIO()
    if mode == "scaled":
        im = im.resize((156, 104), Image.Resampling.LANCZOS)
    im.save(buf, "JPEG", quality=74 if mode == "compressed" else 94)
    return b64encode(buf.getvalue()).decode("ascii")


def rows(n, prefix, start=0):
    return [dict(id=f"{prefix}{i:03}", text=f"几何拼花 · mosaic {i}",
                 image_base64=encode(pattern(start+i))) for i in range(1, n+1)]


def write(name, data):
    pq.write_table(pa.Table.from_pylist(data), OUT / (name + ".parquet"))


def build():
    for sub in ("covers", "formats"):
        (OUT/sub).mkdir(parents=True, exist_ok=True)
    for i, key in enumerate("practice apple car mosaic stripes grid compare leakage".split()):
        im = icon(1, key == "apple") if key in ("apple", "car") else pattern(120+i)
        im.save(OUT/"covers"/(key+".img"), "JPEG")
    pattern(608).save(OUT/"covers"/"replace-row-3.jpg")
    for key, n in [("apple", 24), ("car", 24), ("mosaic", 36), ("stripes", 48)]:
        data = rows(n, key, n*5)
        for i, r in enumerate(data):
            if key in ("apple", "car"):
                r.update(text=key, image_base64=encode(icon(i, key == "apple")))
            elif key == "stripes":
                r["text"] = "拼花变体 · tile"
        write("sample-"+key, data)
    a = rows(6, "S")
    a[1]["text"], a[2]["image_base64"], a[4]["id"] = " ", "!", a[3]["id"]
    a[5].update(text=None, image_base64=None)
    write("datascope-demo", a)
    for n, prefix, name in [(24, "C", "datascope-clean-24"), (60, "M", "datascope-mixed-60"), (100, "D", "class-100")]:
        a = rows(n, prefix)
        a[0]["text"] = "彩色几何拼花"
        if n == 60:
            for j in (7, 14, 42):
                a[j-1]["text"] = ""
            for j in (21, 28, 42, 56):
                a[j-1]["image_base64"] = "!"
            for j in (36, 60):
                a[j-1]["id"] = a[j-2]["id"]
        if n == 100:
            a[36].update(id="D036", text="   ", image_base64="bad!")
        write(name, a)
    a = rows(128, "G")
    write("grid-original", a)
    a[0]["text"] = "a blue car"
    a[5]["text"], a[10]["image_base64"], a[92]["text"] = "   ", "!", None
    a[15].update(id=a[14]["id"], text=None, image_base64=None)
    for j in (23, 68):
        a[j]["image_base64"] = a[j-1]["image_base64"]
    write("grid-practice", a)
    a = rows(200, "R")
    a[0]["text"], a[2]["image_base64"], a[5]["id"] = " ", "!", a[1]["id"]
    a[8]["image_base64"], a[14]["text"], a[21]["image_base64"] = a[4]["image_base64"], None, None
    write("sample-practice", a)
    a = rows(12, "T")
    for j, mode in [(1, "compressed"), (3, "scaled"), (5, "exact")]:
        a[j]["image_base64"] = encode(pattern(j), mode)
    a[1]["text"] = a[0]["text"]
    write("grid-compare", a)
    write("leakage-train", rows(60, "Train"))
    test = rows(24, "Test", 200)
    truth = []
    for j, k, mode in [(2,5,"exact"), (4,10,"compressed"), (6,21,"scaled"),
                       (11,32,"compressed"), (16,40,"scaled"), (21,54,"exact")]:
        test[j-1]["image_base64"] = encode(pattern(k), mode)
        truth.append(dict(row=j, training_row=k, transformation=mode))
    write("leakage-test", test)
    (OUT/"leakage-truth.json").write_text(json.dumps(truth, indent=2), encoding="utf8")
    data = rows(24, "I")
    for j, r in enumerate(data, 1):
        apple = j % 2 == 1
        r.update(text="苹果 · apple" if apple != (j in (3,9,18,24)) else "汽车 · car",
                 image_base64=encode(icon(j, apple)))
    write("semantic", data)
    for split, limit in [("train", 18), ("test", 8)]:
        write("classes-"+split, [dict(r, text="apple" if i < limit else "car",
              image_base64=encode(icon(i, i < limit))) for i, r in enumerate(data)])
    folder = OUT/"formats"
    with (folder/"labels.csv").open("w", newline="", encoding="utf8") as c, \
            (folder/"labels.jsonl").open("w", encoding="utf8") as f:
        writer = csv.DictWriter(c, fieldnames=["key","caption","photo"])
        writer.writeheader()
        for i in range(1, 25):
            row = dict(key=str(i), caption="mosaic", photo=f"{i:02}.jpg")
            pattern(i).save(folder/row["photo"])
            writer.writerow(row)
            print(json.dumps(row), file=f)


if __name__ == "__main__":
    build()
