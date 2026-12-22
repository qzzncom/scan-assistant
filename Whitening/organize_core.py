"""Page analysis in scan order. OCR coordinates always refer to the full page."""

from locale_text import tr
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import cv2 as cv
import numpy as np


def load(path):
    image = cv.imdecode(np.fromfile(path, dtype=np.uint8), cv.IMREAD_COLOR)
    if image is None or min(image.shape[:2]) < 12:
        raise ValueError(tr("图片损坏或尺寸太小"))
    return image


def save(path, image):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, data = cv.imencode(
        path.suffix,
        image,
        [cv.IMWRITE_JPEG_QUALITY, 95] if path.suffix == ".jpg" else [],
    )
    if not ok:
        raise ValueError(tr("无法编码图片"))
    path.write_bytes(data.tobytes())


def small(im, n):
    scale = min(1, n / max(im.shape[:2]))
    return (
        cv.resize(im, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
        if scale < 1
        else im
    )


def safe(value):
    name = re.sub(r"[^\w\-\u4e00-\u9fff（）()]", "", value or "")[:42]
    return (
        name
        if name and not re.fullmatch("CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", name, re.I)
        else "待核对"
    )


@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(
        intra_op_num_threads=3, inter_op_num_threads=1, det_limit_side_len=1000
    )


def recognize(im):
    sampling = small(im, 2200)
    scale = im.shape[0] / sampling.shape[0]
    lines = []
    for box, t, score in engine()(sampling)[0] or []:
        if not t.strip():
            continue
        pts = np.array(box) * scale
        x, y = pts.min(axis=0).round().astype(int).tolist()
        r, b = pts.max(axis=0).round().astype(int).tolist()
        text = unicodedata.normalize("NFKC", t.strip())
        text = re.sub(r"[\x00-\x1f]", " ", text)
        lines.append(dict(x=x, y=y, r=r, b=b, t=text, c=round(float(score), 3)))
    return sorted(lines, key=lambda a: (a["y"], a["x"]))


def by_row(lines):
    rows = []
    for a in sorted(lines, key=lambda l: (l["y"] + l["b"], l["x"])):
        if not rows or min(rows[-1][0]["b"], a["b"]) - max(
            rows[-1][0]["y"], a["y"]
        ) < 0.4 * min(a["b"] - a["y"], rows[-1][0]["b"] - rows[-1][0]["y"]):
            rows.append([])
        rows[-1].append(a)
    return [
        "  ".join(l["t"] for l in sorted(row, key=lambda l: l["x"])) for row in rows
    ]


def folio(lines, w, h):
    candidates = []
    for a in lines:
        y = (a["b"] + a["y"]) / (2 * h)
        if 0.085 < y < 0.885 or a["c"] < 0.6:
            continue
        t = re.sub(r"\s+", "", a["t"])
        m = re.fullmatch(
            r"[-—·•(\[【]*第?(\d{1,4})页?(?:[/,共]+\d{1,4}页?)?[-—·•)\]】]*", t
        )
        if not m:
            m = re.search(r"第(\d{1,4})页(?:共\d+页)?$", t)
        if not m or int(m[1]) == 0:
            continue
        score = (2 if "页" in t else 0) + (y > 0.88) + a["c"] - min(y, 1 - y)
        candidates.append((score, int(m[1])))
    return max(candidates)[1] if candidates else None


def sequence(pages):
    seen = {}
    contents = {}
    previous = None
    for i, p in enumerate(pages):
        n = p["number"]
        signature = "".join(re.sub(r"\W", "", a["t"]) for a in p.get("lines", []))
        if len(signature) > 45:
            if signature in contents and n not in seen:
                p["issues"].append(
                    tr("正文与扫描第 {0} 页相同，请核对重复页", contents[signature])
                )
            contents.setdefault(signature, i + 1)
        if n is None:
            p["issues"].append(tr("页码未识别"))
            continue
        if n in seen:
            p["issues"].append(tr("页码重复，与扫描第 {0} 页相同", seen[n]))
        else:
            seen[n] = i + 1
        if previous:
            j, last = previous
            if n < last:
                p["issues"].append(tr("页序倒置，前一可读页为 {0}", last))
            elif n - last > i - j:
                if i - j == 1:
                    missing = f"{last + 1}" if n == last + 2 else f"{last + 1}–{n - 1}"
                    p["issues"].append(tr("疑似漏页 ") + missing)
                else:
                    p["issues"].append(tr("页码从 {0} 跳到 {1}，中间有未识别页", last, n))
            elif n - last < i - j and n > last:
                p["issues"].append(tr("页序异常，核对中间未识别页"))
        previous = (i, n)


def quality(image, lines):
    im = small(image, 1350)
    gray = cv.cvtColor(im, cv.COLOR_BGR2GRAY)
    h, w = gray.shape
    mean = float(gray.mean())
    ink = float((gray < 185).mean())
    lap = cv.Laplacian(gray, cv.CV_32F)
    detail = float(np.mean(lap**2))
    flags = []
    if ink < 0.001 and len(lines) < 2:
        flags.append(tr("疑似空白或字迹极浅"))
    if mean < 120:
        flags.append(tr("整体偏暗"))
    if (gray >= 253).mean() > 0.80 and ink < 0.012 and (gray > 180).mean() > 0.98:
        flags.append(tr("疑似过曝，请核对浅字"))
    if ink > 0.002 and detail < 55:
        flags.append(tr("疑似模糊"))
    if len(lines) >= 4 and sum(a["c"] < 0.72 for a in lines) > len(lines) * 0.35:
        flags.append(tr("文字识别置信度偏低"))
    ih, iw = image.shape[:2]
    if any(
        a["x"] < 0.004 * iw
        or a["y"] < 0.004 * ih
        or a["r"] > 0.996 * iw
        or a["b"] > 0.996 * ih
        for a in lines
    ):
        flags.append(tr("文字紧贴边缘，疑似裁切不完整"))
    else:
        edges = [gray[:2], gray[-2:], gray[:, :2], gray[:, -2:]]
        if any(0.012 < (e < 125).mean() < 0.68 for e in edges):
            flags.append(tr("边缘有墨迹，核对裁切"))
    # Edge-connected, substantial solid blobs only. A photo can also trigger this warning.
    skin = cv.inRange(
        cv.cvtColor(im, cv.COLOR_BGR2YCrCb), (45, 136, 73), (249, 182, 128)
    )
    solid = cv.morphologyEx(
        np.uint8(gray < 85) * 255, cv.MORPH_OPEN, np.ones((13, 13), np.uint8)
    )
    for mask in (skin, solid):
        stats = cv.connectedComponentsWithStats(
            cv.morphologyEx(mask, cv.MORPH_OPEN, np.ones((7, 7), np.uint8))
        )[2][1:]
        if any(
            0.006 * w * h < area < 0.32 * w * h
            and min(x, y, w - x - ww, h - y - hh) < 0.025 * min(w, h)
            for x, y, ww, hh, area in stats
        ):
            flags.append(tr("边缘疑似手部或物体遮挡"))
            break
    return dict(
        brightness=round(mean),
        sharpness=round(detail, 1),
        ink=round(100 * ink, 2),
        issues=flags,
    )


def identity(lines, h):
    top = [a for a in lines if a["y"] < 0.36 * h]
    rows = by_row(top)
    header = "\n".join(re.sub(r"\s+", "", s) for s in rows)
    raw = re.search(r"(?:姓名|学生姓名|名字)[:_]*(.{1,15})", header)
    name = ""
    if raw:
        candidate = re.split(
            r"班级|学号|姓名|学校|考号|座号|分数|得分|日期|科目|考场|性别|成绩|年级|[\d:_]",
            raw[1],
        )[0]
        if re.fullmatch(r"[\u4e00-\u9fff·]{2,5}", candidate):
            name = candidate
    klass = re.search(
        r"(?:班级[:_]*)?((?:[一二三四五六七八九高初小\d]{1,4}年?级?)?\(?[一二三四五六七八九十\d]{1,4}\)?班)",
        header,
    )
    if not klass:
        klass = re.search(r"班级[:_]*([\d一二三四五六七八九高初()]{1,10})", header)
    subject = re.search(
        r"数学|语文|英语|物理|化学|历史|道德与法治|生物|政治|地理|科学|信息技术|美术|音乐",
        header,
    )
    if any(a["c"] < 0.72 and "姓名" in a["t"] for a in top):
        name = ""
    return dict(
        name=name,
        group=klass[1] if klass else "",
        subject=subject[0] if subject else "",
    )


CHAPTER = (
    r"(?:第[零〇一二三四五六七八九十百千万两\d]+(?:章|单元|篇|部分)|chapter\s+[\divx]+)"
)


def chapters(pages):
    starts = {}
    toc = []
    page_map = {}
    for i, p in enumerate(pages):
        if p["number"]:
            page_map.setdefault(p["number"], []).append(i)
        rows = by_row(p["lines"])
        entries = []
        for t in rows:
            m = re.match(r"^(.{2,70}?)(?:[.·…_]{2,}|\s{2,})\s*(\d{1,4})$", t)
            if m:
                entries.append((m[1].strip(), int(m[2])))
        if (
            any(
                re.sub(r"\s", "", t).lower() in ("目录", "contents", "目次")
                for t in rows[:5]
            )
            or len(entries) >= 4
        ):
            toc.extend(entries)
            continue
        heights = [l["b"] - l["y"] for l in p["lines"]]
        for l in p["lines"]:
            title = l["t"].strip()
            if l["y"] > 0.42 * p["h"] or l["c"] < 0.68 or len(title) > 64:
                continue
            if re.match(CHAPTER, title, re.I) and (
                l["y"] > 0.065 * p["h"] or l["b"] - l["y"] >= 1.2 * np.median(heights)
            ):
                if not any(
                    re.sub(r"\s", "", title) == re.sub(r"\s", "", v)
                    for v in starts.values()
                ):
                    starts[i] = title
                break
    for title, n in toc:
        if len(page_map.get(n, [])) == 1:
            starts[page_map[n][0]] = title
    if 0 not in starts:
        starts[0] = tr("前置页") if starts else tr("全书（未定位章节）")
    return sorted(starts.items())


def topic(text):
    groups = [
        (tr("角与几何"), "三角|平行|垂直|角|直线|相交|几何|全等|相似|圆|∠|°"),
        (tr("函数与图像"), "函数|坐标|抛物线|斜率"),
        (tr("方程与不等式"), "方程|不等式|求解|解出|未知数"),
        (tr("统计与概率"), "概率|统计|频率|平均数|中位数"),
        (tr("分数与比例"), "分数|分母|百分|比例|比值|%"),
        (tr("面积与体积"), "周长|面积|体积|容积"),
        (tr("数与代数"), "计算|化简|代数|求值|[+÷×=]"),
        (tr("阅读理解"), "阅读|短文|段落|文章"),
        (tr("字词与语法"), "拼音|成语|造句|填词|词性|时态"),
        (tr("力与运动"), "重力|摩擦力|速度|加速度"),
        (tr("电路"), "电阻|电流|电压"),
    ]
    return next((k for k, exp in groups if re.search(exp, text)), tr("知识点待核对"))


def crosses(im, text_height=0):
    # Require two intersecting red diagonals. An isolated check mark has no upper pair.
    b, g, r = cv.split(im.astype(np.int16))
    mask = np.uint8((r > 100) & (r - g > 45) & (r - b > 38)) * 255
    h, w = mask.shape
    if not mask.any():
        # Monochrome enhancement removes red ink. Only consider large marks
        # well above the body glyph size, avoiding printed multiplication signs.
        mask = np.uint8(cv.cvtColor(im, cv.COLOR_BGR2GRAY) < 158) * 255
        min_size = max(0.025 * h, 1.25 * text_height)
    else:
        min_size = 0
    kernel = np.ones((max(2, h // 800),) * 2, np.uint8)
    out = []
    for x, y, a, b, area in cv.connectedComponentsWithStats(cv.dilate(mask, kernel))[2][
        1:
    ]:
        if not (
            max(0.009 * w, min_size * 0.65) < a < 0.24 * w
            and max(0.007 * h, min_size) < b < 0.14 * h
            and 0.4 < a / b < 2.9
            and 0.04 < area / (a * b) < 0.68
        ):
            continue
        v = cv.resize(mask[y : y + b, x : x + a], (40, 40))
        yy, xx = np.where(v > 70)
        if len(xx) < 28:
            continue
        d = np.abs(xx - yy) < 7
        u = np.abs(xx + yy - 39) < 7
        if (d | u).mean() > 0.65 and all(
            np.count_nonzero(m) >= 3
            for m in (d & (xx < 14), d & (xx > 25), u & (xx < 14), u & (xx > 25), d & u)
        ):
            out.append((int(x + a / 2), int(y + b / 2)))
    return out


def wrong_regions(im, lines, manual=None):
    h, w = im.shape[:2]
    heads = []
    for l in lines:
        m = re.match(r"^\s*(?:第\s*)?(\d{1,3})\s*(?:[.、)题:]|\s+\D)", l["t"])
        if m and l["x"] < w * 0.68 and not re.match(r"^\d+\.\d", l["t"]):
            heads.append((int(m[1]), l["x"], l["y"]))
    heads.sort(key=lambda p: p[2])
    two = any(0.43 * w < x < 0.68 * w for _, x, y in heads) and any(
        x < 0.2 * w for _, x, y in heads
    )
    out = []
    points = crosses(im, np.median([l["b"] - l["y"] for l in lines]) if lines else 0)
    points.extend(
        ((l["x"] + l["r"]) // 2, (l["y"] + l["b"]) // 2)
        for l in lines
        if re.search(r"答错|错误答案|不得分|错题|[✗✘❌]|^错$", l["t"])
    )
    bands = [(0, w // 2), (w // 2, w)] if two else [(0, w)]
    for left, right in bands:
        anchors = [(n, y) for n, x, y in heads if left <= x < right]
        if not anchors and manual is None:
            anchors = [(None, 0)]
        for j, (q, y) in enumerate(anchors):
            y1 = max(0, y - round(0.006 * h))
            y2 = (
                max(y1 + 1, anchors[j + 1][1] - round(0.006 * h))
                if j + 1 < len(anchors)
                else h
            )
            specified = manual is not None and q == manual
            if not specified and not any(
                left <= x < right and y1 <= v < y2 for x, v in points
            ):
                continue
            txt = " ".join(
                l["t"] for l in lines if left <= l["x"] < right and y1 <= l["y"] < y2
            )
            out.append(
                dict(
                    question=q,
                    box=[left, y1, right, y2],
                    topic=topic(txt),
                    source=tr("手动指定") if specified else tr("批改标记待核对"),
                )
            )
    return out
