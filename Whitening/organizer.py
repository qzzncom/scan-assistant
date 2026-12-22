"""Scanner job runner. Pages come from the UI, never from a model-supplied path."""

from locale_text import tr, LANGUAGE
import json
import sys
import tempfile
import time
from html import escape
from pathlib import Path
from urllib.parse import quote

import cv2 as cv
import numpy as np

from organize_core import (
    load,
    save,
    small,
    quality,
    recognize,
    folio,
    sequence,
    identity,
    wrong_regions,
)


def tune(im, root):
    from whiten_core import Params, normalize_estimated, allowed_mask

    out = root / "净白对比"
    out.mkdir()
    rgb = small(im, 1600)[:, :, ::-1].astype("f") / 255
    p = Params()
    normalized, _, _, _, capped = normalize_estimated(rgb, p)
    gray = np.clip(normalized, 0, 1)
    mask = allowed_mask(normalized, capped, p)
    paper = (gray > 0.93) & ~capped
    faint = (gray > 0.78) & (gray < 0.94)
    results = []
    for tone, a, b, area in [
        ("soft", 0.92, 0.98, mask),
        ("strong", 0.86, 0.95, ~capped),
    ]:
        q = np.clip((gray - a) / (b - a), 0, 1)
        lift = area * q * q * (3 - 2 * q) * (1 - gray)
        for strength in [0, 25, 50, 75, 100] if tone == "soft" else [25, 50, 75, 100]:
            v = gray + strength / 100 * lift
            white = float(v[paper].mean()) if paper.any() else 0.0
            loss = float((v - gray)[faint].mean()) if faint.any() else 0.0
            # Aim just under clipping, prefer the gentler preset if tied.
            score = (
                abs(0.985 - white)
                + 2.4 * loss
                + max(0.0, float((v >= 0.999).mean()) - 0.20) * 0.012
                + strength * 0.000008
                + (0.001 if tone == "strong" else 0)
            )
            name = f"{tone}-{strength}.jpg"
            save(out / name, np.uint8(v * 255))
            results.append(
                dict(
                    tone=tone,
                    strength=strength,
                    white=round(white * 255, 1),
                    loss=round(loss * 255, 2),
                    score=round(score, 6),
                    image=name,
                )
            )
    best = min(results, key=lambda a: a["score"])
    return best, results


def report(root, pages, summary, comparison, starts):
    links = []
    for path in sorted(root.glob("*")):
        if path.name.startswith(".") or path.name == "预览":
            continue
        links.append(f'<a href="{quote(path.name)}">{escape(tr(path.name))}</a>')
    extra = ""
    if starts:
        extra += "<h2>" + tr("分章位置") + "</h2>" + "".join(
            f"<p>{tr('第 {0} 页', i + 1)}　{escape(name)}</p>" for i, name in starts
        )
    if comparison:
        extra += f'<h2>{tr("净白样张")}</h2><p>{tr("在最后一页成片上使用背景估计。净白越强，浅字越需要复核。可在应用中采用推荐参数。")}</p><div class="grid">'
        for t in comparison:
            name = tr("保留浅字") if t["tone"] == "soft" else tr("去透字")
            file = quote("净白对比/" + t["image"])
            tag = tr(" · 推荐") if t == summary["best"] else ""
            extra += f'<article><a href="{file}"><img src="{file}"></a><b>{name} {t["strength"]}%{tag}</b><small>{tr("纸白")} {t["white"]} / 255　{tr("浅字提亮")} {t["loss"]}</small></article>'
        extra += "</div>"
    cards = []
    for i, p in enumerate(pages, 1):
        title = tr("扫描第 {0} 页　·　印刷页码 ", i) + str(p["number"] or tr("待核对"))
        items = " · ".join(
            filter(None, [p.get("group"), p.get("name"), p.get("subject")])
        )
        if p.get("wrong"):
            items += "　" + tr("{0} 处错题候选", len(p['wrong']))
        flag = " · ".join(p["issues"])
        pic = quote(f"预览/{i:04d}.jpg")
        cards.append(
            f'<article data-flag="{int(bool(flag))}"><a href="{pic}"><img loading="lazy" src="{pic}"></a><b>{title}</b><small>{escape(Path(p["file"]).name)}　{tr("亮度")} {p["brightness"]}　{tr("清晰度")} {p["sharpness"]}</small><p>{escape(items)}</p><strong>{escape(flag)}</strong></article>'
        )
    html = """<!doctype html><html lang="LANGCODE"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';img-src 'self' file:"><title>REPORTTITLE</title>
<style>body{margin:36px auto;max-width:1140px;padding:0 24px;background:#f4f6f8;color:#19334a;font:16px/1.6 system-ui}h1{font-size:30px;margin:0}a{color:#1169bc;text-decoration:none}nav{display:flex;flex-wrap:wrap;gap:16px;margin:14px 0}small{display:block;color:#567}strong{color:#a64312}article{background:white;padding:16px;border-radius:13px;box-shadow:0 2px 8px #173a5110;overflow-wrap:anywhere}article p{margin:5px 0}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:16px;margin-top:15px}img{display:block;width:100%;height:230px;object-fit:contain;margin-bottom:14px;background:#eef1f4}#only:checked~.grid article[data-flag="0"]{display:none}label{cursor:pointer}</style>"""
    html = html.replace("LANGCODE", LANGUAGE).replace("REPORTTITLE", tr("扫描整理报告"))
    html += f'<h1>{tr("扫描整理报告")}</h1><p>{escape(summary["message"])}</p><nav>{"".join(links)}</nav>{extra}<h2>{tr("逐页复核")}</h2><small>{tr("清晰度只适合相似版式间比较。请对照原页核对文字、批改标记和页码。建议重拍模糊、遮挡或缺边的页面。")}</small><input type="checkbox" id="only"><label for="only">{tr("只显示需复核页面")}</label><div class="grid">{"".join(cards)}</div></html>'
    (root / "整理报告.html").write_text(html, encoding="utf8")


def run(job, progress=lambda msg: None):
    files = [Path(f) for f in job["files"]]
    if not files:
        raise ValueError(tr("请先扫描或选择图片文件夹"))
    task = job["task"]
    if task not in (
        "all",
        "audit",
        "archive",
        "book",
        "mistakes",
        "structure",
        "formula",
        "tune",
        "quick",
    ):
        raise ValueError(tr("未知整理任务"))
    for f in files:
        if (
            f.is_symlink()
            or not f.is_file()
            or f.parent != files[0].parent
            or f.suffix.lower() not in (".jpg", ".jpeg", ".png")
        ):
            raise ValueError(tr("仅处理同一目录中的本次扫描图片"))
    if task == "quick":
        flags = quality(load(files[-1]), [])["issues"]
        return dict(
            message=(tr("建议重拍 ") + files[-1].name + " · " + " · ".join(flags))
            if flags
            else tr("未发现明显画质问题"),
            quick=True, retake=bool(flags),
        )
    from organize_export import archive, mistakes, split_book, structured

    pages = []
    root = Path(
        tempfile.mkdtemp(
            prefix=time.strftime("智能整理-%Y%m%d-%H%M%S-"), dir=files[0].parent
        )
    )

    def selected(s):
        return task in ("all", s)

    flags = []
    for i, file in enumerate(files, 1):
        progress(tr("第 {0} / {1} 页 · 本地识别", i, len(files)))
        im = load(file)
        h, w = im.shape[:2]
        lines = recognize(im) if task not in ("tune", "formula") else []
        info = identity(lines, h)
        item = dict(
            file=str(file),
            w=w,
            h=h,
            number=folio(lines, w, h),
            lines=lines,
            wrong=[],
            **info,
            **quality(im, lines),
        )
        if selected("mistakes"):
            manual = job.get("question") if job.get("page") == i else None
            item["wrong"] = wrong_regions(im, lines, manual)
            if manual is not None and not any(
                r["question"] == manual for r in item["wrong"]
            ):
                item["issues"].append(tr("未找到指定题号，请核对"))
        if selected("archive") and not all(info.values()):
            item["issues"].append(tr("归档信息不全"))
        if selected("audit") and not lines:
            item["issues"].append(tr("未读到正文"))
        save(root / "预览" / f"{i:04d}.jpg", small(im, 1150))
        pages.append(item)
    if task in ("audit", "book", "all"):
        sequence(pages)
    summary = {"count": len(pages)}
    notes = [tr("{0} 页", len(pages))]
    for i, p in enumerate(pages, 1):
        if p["issues"]:
            flags.append(dict(page=i, number=p["number"], issues=p["issues"]))
    summary["alerts"] = flags[:100]
    summary["flagged"] = len(flags)
    if flags:
        notes.append(tr("{0} 页待核对", len(flags)))
    if selected("archive"):
        progress(tr("按班级和科目归档"))
        archive(root, pages)
        summary["unassigned"] = sum(
            not (p["name"] and p["group"] and p["subject"]) for p in pages
        )
        notes.append(tr("已归档，信息不全 {0} 页", summary['unassigned']))
    if selected("mistakes"):
        progress(tr("按知识点归集批改标记"))
        mistakes(root, pages)
        summary["wrong"] = sum(len(p["wrong"]) for p in pages)
        notes.append(tr("{0} 处错题候选", summary['wrong']))
    starts = []
    if selected("book"):
        progress(tr("生成书签和分章 PDF"))
        starts = split_book(root, pages)
        summary["starts"] = [
            i + 1
            for i, title in starts
            if title not in (tr("前置页"), tr("全书（未定位章节）"))
        ]
        notes.append(tr("{0} 个章节起点", len(summary['starts'])))
    if selected("structure") or task == "formula":
        progress(tr("生成 Word、Excel 和 LaTeX"))
        nt, nf = structured(root, pages, task == "formula")
        summary.update(tables=nt, formulas=nf)
        notes.append(tr("{0} 张表 · {1} 个公式候选", nt, nf))
    comparison = []
    if selected("tune"):
        progress(tr("比较净白样张"))
        best, comparison = tune(load(files[-1]), root)
        summary["best"] = best
        notes.append(tr("推荐净白 {0}%", best['strength']))
    summary["message"] = " · ".join(notes)
    data = [{**p, "file": Path(p["file"]).name} for p in pages]
    (root / "识别明细.json").write_text(
        json.dumps(
            {
                "pages": data,
                "summary": summary,
                "samples": comparison,
                "chapters": starts,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf8",
    )
    report(root, pages, summary, comparison, starts)
    return dict(**summary, report=str(root / "整理报告.html"))


def main():
    def emit(data):
        sys.stdout.buffer.write(
            json.dumps(data, ensure_ascii=False).encode("utf8") + b"\n"
        )
        sys.stdout.buffer.flush()

    cv.setNumThreads(3)
    try:
        result = run(
            json.loads(sys.stdin.buffer.read()), lambda msg: emit({"progress": msg})
        )
        emit({"done": result})
    except Exception as error:
        print(str(error), file=sys.stderr)
        emit(
            {
                "error": tr("整理失败，请检查图片与可写空间。")
                + (
                    str(error)
                    if isinstance(error, ValueError)
                    else type(error).__name__
                )[:90]
            }
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
