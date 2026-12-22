"""Offline formats. No OCR output is executed as a formula, hyperlink or TeX command."""

from locale_text import tr
from pathlib import Path
import io
import json
import re
from functools import lru_cache

import cv2 as cv
import numpy as np
from organize_core import load, save, safe, by_row, chapters, small


@lru_cache(maxsize=1)
def math_models():
    import onnxruntime as ort

    root = Path(__file__).with_name("MathModels")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.inter_op_num_threads = 1
    sessions = [
        ort.InferenceSession(
            str(root / (name + ".onnx")),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        for name in ("image_resizer", "encoder", "decoder")
    ]
    tokens = json.loads((root / "tokenizer.json").read_text(encoding="utf8"))["model"][
        "vocab"
    ]
    return *sessions, {v: k for k, v in tokens.items()}


def equation(image):
    """Greedy CPU inference for isolated print using RapidLaTeXOCR ONNX assets."""
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    if np.ptp(gray) < 28:
        return ""
    gray = cv.normalize(gray, None, 0, 255, cv.NORM_MINMAX)
    if gray.mean() < 128:
        gray = 255 - gray
    x, y, w, h = cv.boundingRect(np.uint8(gray < 128))
    if min(w, h) < 3:
        return ""
    region = gray[y : y + h, x : x + w]
    resizer, encoder, decoder, vocab = math_models()
    heights = [
        v[3]
        for v in cv.connectedComponentsWithStats(np.uint8(region < 150))[2][1:]
        if v[4] >= 5 and v[3] > max(2, h * 0.11) and v[2] < 0.8 * w
    ]
    # The encoder expects typeset glyphs at about 16 pixels, regardless of the camera DPI.
    glyph = np.percentile(heights, 75) if heights else h
    scale = min(16 / glyph, 672 / w, 192 / h)
    for _ in range(5):
        width, height = max(1, round(w * scale)), max(1, round(h * scale))
        pad = np.full(
            (((height + 31) // 32) * 32, ((width + 31) // 32) * 32), 255, np.uint8
        )
        pad[:height, :width] = cv.resize(
            region,
            (width, height),
            interpolation=cv.INTER_AREA if scale < 1 else cv.INTER_CUBIC,
        )
        tensor = ((pad.astype("f") / 255 - 0.7931) / 0.1738)[None, None]
        new_width = min(
            672, (np.argmax(resizer.run(None, {"input": tensor})[0]).item() + 1) * 32
        )
        ratio = min(new_width / w, 192 / h, 18 / glyph)
        if pad.shape[1] == new_width or abs(scale - ratio) < 0.001:
            break
        scale = ratio
    context = encoder.run(None, {"input": tensor})[0]
    ids = [1]
    for _ in range(156):
        x = np.array([ids], np.int64)
        logits = decoder.run(
            None, {"x": x, "mask": np.ones_like(x, dtype=bool), "context": context}
        )[0]
        token = int(np.argmax(logits[0, -1]))
        if token == 2:
            break
        if (
            token not in vocab
            or token < 3
            or (len(ids) > 8 and len(set(ids[-8:])) == 1)
        ):
            return ""
        ids.append(token)
    else:
        return ""
    return "".join(vocab[i] for i in ids[1:]).replace("Ġ", " ").strip()


def _axes(values, threshold, scale):
    inds = np.flatnonzero(values > threshold)
    if not inds.size:
        return []
    groups = np.split(inds, np.flatnonzero(np.diff(inds) > max(3, scale // 280)) + 1)
    return [int(np.median(g)) for g in groups]


def tables(im, lines):
    gray = cv.cvtColor(im, cv.COLOR_BGR2GRAY)
    h, w = gray.shape
    bw = cv.adaptiveThreshold(
        gray, 255, cv.ADAPTIVE_THRESH_MEAN_C, cv.THRESH_BINARY_INV, 25, 9
    )
    hz = cv.morphologyEx(bw, cv.MORPH_OPEN, np.ones((1, max(20, w // 24)), np.uint8))
    vt = cv.morphologyEx(bw, cv.MORPH_OPEN, np.ones((max(18, h // 35), 1), np.uint8))
    boxes = cv.connectedComponentsWithStats(
        cv.dilate(hz | vt, np.ones((3, 3), np.uint8))
    )[2][1:]
    result = []
    for x, y, a, b, _ in sorted(boxes, key=lambda v: v[1]):
        if a < 0.18 * w or b < 0.04 * h:
            continue
        xx = [x + t for t in _axes(vt[y : y + b, x : x + a].mean(0), 90, w)]
        yy = [y + t for t in _axes(hz[y : y + b, x : x + a].mean(1), 100, h)]
        if not (3 <= len(xx) <= 100 and 3 <= len(yy) <= 600):
            continue
        cells = [[[] for _ in xx[1:]] for _ in yy[1:]]
        for l in lines:
            cx, cy = (l["x"] + l["r"]) / 2, (l["y"] + l["b"]) / 2
            if xx[0] < cx < xx[-1] and yy[0] < cy < yy[-1]:
                cells[np.searchsorted(yy, cy) - 1][np.searchsorted(xx, cx) - 1].append(
                    l["t"]
                )
        result.append([[" ".join(c) for c in row] for row in cells])
    return result


def write_pdf(path, pages, marks):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pdf = Canvas(str(path), pageCompression=1)
    pdf.setTitle(path.stem)
    for i, p in enumerate(pages):
        factor = 842 / max(p["w"], p["h"])
        w, h = p["w"] * factor, p["h"] * factor
        pdf.setPageSize((w, h))
        if i in marks:
            key = "p" + str(i)
            pdf.bookmarkPage(key)
            pdf.addOutlineEntry(marks[i], key, 0)
        pdf.drawImage(ImageReader(io.BytesIO(Path(p["file"]).read_bytes())), 0, 0, w, h)
        for line in p["lines"]:
            value = line["t"]
            size = max(1, (line["b"] - line["y"]) * factor * 0.84)
            t = pdf.beginText(line["x"] * factor, h - line["b"] * factor)
            t.setFont("STSong-Light", size)
            t.setTextRenderMode(3)
            t.setHorizScale(
                100
                * (line["r"] - line["x"])
                * factor
                / max(0.1, pdfmetrics.stringWidth(value, "STSong-Light", size))
            )
            t.textOut(value)
            pdf.drawText(t)
        pdf.showPage()
    pdf.save()


def split_book(root, pages):
    folder = root / "分章"
    folder.mkdir()
    starts = chapters(pages)
    write_pdf(folder / "全书含书签.pdf", pages, dict(starts))
    for j, (start, title) in enumerate(starts):
        end = starts[j + 1][0] if j + 1 < len(starts) else len(pages)
        if len(starts) > 1:
            write_pdf(
                folder / f"{j + 1:02d}-{safe(title)}.pdf", pages[start:end], {0: title}
            )
    return starts


def _document(title):
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.oxml.ns import qn

    doc = Document()
    doc.core_properties.title = title
    default = doc.styles["Normal"]
    default.font.name = "Calibri"
    default.font.size = Pt(11)
    default.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    default.paragraph_format.space_after = Pt(5)
    default.paragraph_format.line_spacing = 1.28
    for key in ("Title", "Heading 1", "Heading 2"):
        s = doc.styles[key]
        s.font.name = "Calibri"
        s.font.color.rgb = RGBColor.from_string("1D4058")
        s.element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")
    doc.add_heading(title, 0)
    return doc


def mistakes(root, pages):
    from docx.shared import Inches

    folder = root / "错题集"
    folder.mkdir()
    groups = {}
    for j, p in enumerate(pages, 1):
        if not p["wrong"]:
            continue
        im = load(p["file"])
        for i, reg in enumerate(p["wrong"], 1):
            student = "-".join(safe(p[k]) for k in ("group", "name"))
            if not p["name"]:
                student += f"-扫描页{j}"
            label = (
                tr("扫描第 {0} 页 · 第 {1} 题", j, reg['question'])
                if reg["question"]
                else tr("扫描第 {0} 页 · 题号待核对", j)
            )
            path = folder / student / safe(reg["topic"]) / f"{j:04d}-{i:02d}.jpg"
            x, y, r, b = reg["box"]
            save(path, im[y:b, x:r])
            groups.setdefault(student, {}).setdefault(reg["topic"], []).append(
                (label, path, reg["source"])
            )
    for student, topics in groups.items():
        doc = _document(student + tr(" · 错题集"))
        doc.add_paragraph(tr("按知识点整理。请核对批改标记和题目范围。"))
        for tag, items in topics.items():
            doc.add_heading(tag, 1)
            for name, path, source in items:
                para = doc.add_heading(name + " · " + source, 2)
                para.paragraph_format.keep_with_next = True
                im = load(path)
                doc.add_picture(
                    str(path), width=Inches(min(6, 6 * im.shape[1] / im.shape[0]))
                )
                doc.add_paragraph(tr("订正  _________________________________________"))
        doc.save(folder / student / "错题集.docx")


def workbook(path):
    import xlsxwriter

    book = xlsxwriter.Workbook(
        str(path), {"strings_to_formulas": False, "strings_to_urls": False}
    )
    head = book.add_format(
        {
            "bg_color": "#1D4058",
            "font_color": "white",
            "bold": True,
            "valign": "vcenter",
        }
    )
    body = book.add_format(
        {"text_wrap": True, "valign": "top", "bottom": 1, "bottom_color": "#DCE7EE"}
    )

    def sheet(name, rows, widths):
        ws = book.add_worksheet(name)
        ws.freeze_panes(1, 1)
        ws.hide_gridlines(2)
        for i, width in enumerate(widths):
            ws.set_column(i, i, width)
        for n, row in enumerate(rows):
            ws.set_row(
                n,
                25
                if not n
                else min(
                    200,
                    20
                    * max(
                        1,
                        max(
                            (
                                len(str(v)) // max(1, int(w / 2)) + 1
                                for w, v in zip(widths, row)
                            ),
                            default=1,
                        ),
                    ),
                ),
            )
            ws.write_row(n, 0, row, body if n else head)
        if len(rows) > 1:
            ws.autofilter(0, 0, len(rows) - 1, len(widths) - 1)

    return book, sheet


def archive(root, pages):
    from shutil import copyfile

    folder = root / "试卷归档"
    folder.mkdir()
    rows = [[tr("扫描页"), tr("班级"), tr("姓名"), tr("科目"), tr("原文件"), tr("归档位置"), tr("状态")]]
    for i, p in enumerate(pages, 1):
        group, name, subject = (safe(p[k]) for k in ("group", "name", "subject"))
        extension = Path(p["file"]).suffix.lower()
        dest = folder / group / subject / f"{group}-{name}-{subject}-{i:04d}{extension}"
        dest.parent.mkdir(exist_ok=True, parents=True)
        copyfile(p["file"], dest)
        rows.append(
            [
                i,
                group,
                name,
                subject,
                Path(p["file"]).name,
                str(dest.relative_to(folder)),
                tr("信息不全") if "待核对" in (name, group, subject) else tr("请核对识别结果"),
            ]
        )
    book, sheet = workbook(folder / "归档清单.xlsx")
    sheet(tr("试卷"), rows, [12, 16, 20, 14, 24, 65, 22])
    book.close()


# Only allow mathematical macros. Do not give a scanned document TeX I/O capabilities.
def math_safe(s):
    allowed = set(
        "frac dfrac tfrac sqrt sum int left right cdot times div pm mp leq geq neq sim approx equiv infty pi theta alpha beta gamma delta Delta sigma mu sin cos tan log ln lim to angle triangle circ degree abs overline vec bar hat binom mathrm mathbf mathit text partial prod cdots ldots in notin subset cup cap forall exists quad qquad big Big le ge perp parallel".split()
    )
    return bool(
        s
        and len(s) <= 600
        and re.fullmatch(r"[A-Za-z0-9\\+*/\-=.,:;^_()<>!{}\[\]| ]+", s)
        and s.count("{") == s.count("}")
        and all(t in allowed for t in re.findall(r"\\([a-zA-Z]+)", s))
        and "^^" not in s
    )


def structured(root, pages, isolated=False):
    from docx.shared import Inches

    folder = root / "可编辑文档"
    folder.mkdir()
    book, sheet = workbook(folder / "表格与文本.xlsx")
    doc = _document(tr("扫描文档"))
    doc.add_paragraph(tr("文字与公式为本地识别结果，请对照文末原页校订。"))
    text = [[tr("扫描页"), tr("行号"), tr("识别文本"), tr("置信度"), tr("左"), tr("上"), tr("右"), tr("下")]]
    tex = [
        r"\documentclass{article}",
        r"\usepackage{amsmath,amssymb,graphicx}",
        r"\begin{document}",
    ]
    formulas = []
    table_count = 0
    for i, p in enumerate(pages, 1):
        im = load(p["file"])
        doc.add_heading(tr("扫描第 {0} 页", i), 1)
        for row in by_row(p["lines"]):
            doc.add_paragraph(row)
        for n, l in enumerate(p["lines"], 1):
            text.append([i, n, l["t"], l["c"], l["x"], l["y"], l["r"], l["b"]])
        grids = tables(im, p["lines"])
        for grid in grids:
            table_count += 1
            sheet(tr("表{0} · 第{1}页", table_count, i), grid, [18] * len(grid[0]))
            table = doc.add_table(rows=0, cols=len(grid[0]))
            table.style = "Table Grid"
            for vals in grid:
                for cell, v in zip(table.add_row().cells, vals):
                    cell.text = v
        p["tables"] = len(grids)
        boxes = []
        if isolated:
            boxes = [(0, 0, p["w"], p["h"])]
        else:
            for a in p["lines"]:
                if (
                    re.search(r"[=+×÷√∑∫≤≥≠^±]|\d\s*[-/]\s*\d", a["t"])
                    and not re.search(r"[\u4e00-\u9fff]", a["t"])
                    and len(a["t"]) >= 3
                ):
                    off = max(4, round((a["b"] - a["y"]) * 0.22))
                    boxes.append(
                        (
                            max(0, a["x"] - off),
                            max(0, a["y"] - off),
                            min(a["r"] + off, p["w"]),
                            min(a["b"] + off, p["h"]),
                        )
                    )
        for j, (x, y, r, b) in enumerate(boxes, 1):
            formula = im[y:b, x:r]
            name = f"math-{i:04d}-{j:03d}.png"
            save(folder / name, formula)
            s = equation(formula)
            formulas.append((i, name, s))
            doc.add_paragraph(tr("公式候选   ") + (s or tr("请参考公式原图")))
            doc.add_picture(
                str(folder / name), width=Inches(min(5, 1.3 * (r - x) / max(1, b - y)))
            )
            tex.append(r"\paragraph{Page " + str(i) + " / " + str(j) + "}")
            if math_safe(s):
                tex.append(r"\[" + s + r"\]")
            tex.append(r"\includegraphics[width=0.6\linewidth]{" + name + "}")
    if not formulas:
        tex.append("No isolated equations detected.")
    tex.append(r"\end{document}")
    (folder / "equations.tex").write_text("\n".join(tex), encoding="utf8")
    sheet(tr("文字明细"), text, [11, 10, 65, 12, 10, 10, 10, 10])
    sheet(tr("公式"), [[tr("扫描页"), tr("公式原图"), tr("LaTeX 候选")], *formulas], [12, 28, 75])
    book.close()
    for i, p in enumerate(pages, 1):
        doc.add_page_break()
        doc.add_heading(tr("原页对照 · {0}", i), 1)
        b = cv.imencode(".jpg", small(load(p["file"]), 1800))[1]
        doc.add_picture(
            io.BytesIO(b.tobytes()), width=Inches(min(6, 7.4 * p["w"] / p["h"]))
        )
    doc.save(folder / "扫描文档.docx")
    return table_count, len(formulas)
