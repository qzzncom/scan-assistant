"""Offline camera and image adapter for the NSH desktop executable.

JSON lines travel over private stdio. The Rust side owns settings, timers and
number allocation. Only previews cross the UI boundary, never the full frames.
"""

from locale_text import set_language, tr
import base64
import io
import json
import os
import queue
import sys
import threading
import time
import uuid
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
import cv2 as cv
import numpy as np
from book_geometry import _page_from_quad, _quads, enhance, stretch_a4
from book_stream import Stream, motion_sample, moved, small
from PIL import Image
from smart_page import guides, ink_ratio, scan, straighten
from whiten_core import Params, build_reference, encode_u8, process

LOCK = threading.Lock()


def emit(**payload):
    with LOCK:
        sys.stdout.buffer.write(
            json.dumps(payload, ensure_ascii=False, allow_nan=False).encode() + b"\n"
        )
        sys.stdout.buffer.flush()


def jpg(bgr, quality=96):
    ok, data = cv.imencode(".jpg", bgr, [cv.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError(tr("无法编码图像"))
    return data.tobytes()


def encoded(bgr):
    return base64.b64encode(jpg(small(bgr, 1056), 84)).decode("ascii")


def read_image(path):
    image = cv.imdecode(
        np.fromfile(path, dtype=np.uint8),
        cv.IMREAD_COLOR | cv.IMREAD_IGNORE_ORIENTATION,
    )
    if image is None:
        raise ValueError(tr("无法读取图片"))
    return image


def rotated(image, turn):
    return np.ascontiguousarray(np.rot90(image, -turn)) if turn else image.copy()


def write_exclusive(path, data):
    with path.open("xb") as f:
        try:
            f.write(data)
            f.flush()
        except OSError:
            f.close()
            path.unlink(missing_ok=True)
            raise


def a4(im):
    h, w = im.shape[:2]
    ratio = 210 / 297 if h >= w else 297 / 210
    dh, dw = max(0, round(w / ratio) - h), max(0, round(h * ratio) - w)
    return cv.copyMakeBorder(
        im,
        dh // 2,
        dh - dh // 2,
        dw // 2,
        dw - dw // 2,
        cv.BORDER_CONSTANT,
        value=(255,) * 3,
    )


def crop_page(image, mode, config):
    h, w = image.shape[:2]
    if mode == "full":
        return image, None
    if mode == "manual":
        x, y, dx, dy = config["box"]
        return image[
            max(0, int(y * h)) : round((y + dy) * h),
            max(0, int(x * w)) : round((x + dx) * w),
        ].copy(), None
    if mode == "freehand":
        pts = np.rint(np.array(config["outline"]) * [w - 1, h - 1]).astype(np.int32)
        if len(pts) < 3 or abs(cv.contourArea(pts)) < 1:
            raise ValueError(tr("请重新圈选"))
        x, y, dx, dy = cv.boundingRect(pts)
        mask = np.zeros((dy, dx), np.uint8)
        cv.fillPoly(mask, [pts - np.array([x, y], np.int32)], 1)
        cropped = image[y : y + dy, x : x + dx].copy()
        _, labels = cv.distanceTransformWithLabels(
            1 - mask, cv.DIST_L2, 5, labelType=cv.DIST_LABEL_PIXEL
        )
        cropped[mask == 0] = cropped[mask != 0][labels[mask == 0] - 1]
        return cropped, mask
    gray = cv.cvtColor(small(image), cv.COLOR_BGR2GRAY)
    _, mask = cv.threshold(
        cv.GaussianBlur(gray, (7, 7), 2), 0, 255, cv.THRESH_BINARY + cv.THRESH_OTSU
    )
    candidates = list(_quads(mask, 0.17, rectangular=mode == "vision"))
    if len(candidates) != 1:
        raise ValueError(tr("纸边不明确，请改为手动框选"))
    return _page_from_quad(candidates[0], gray.shape).render(image), None


def process_page(source, cfg, notices=None):
    p = cfg["prefs"]
    mode = p["cropAlgorithm"] if p["cropEnabled"] else "full"
    style = p["enhancement"]
    use_flat = (
        p["flatEnabled"]
        and cfg.get("flat")
        and style not in ("smartPage", "whiteReference", "whiteEstimated")
        and mode not in ("full", "freehand")
        and (mode != "manual" or p["lockManualCropToA4"])
    )
    if style == "whiteReference" or use_flat:
        ref = read_image(cfg["reference"] if style == "whiteReference" else cfg["flat"])
        if ref.shape != source.shape:
            raise ValueError(tr("分辨率已变化，请重新校准白纸"))
        params = Params(alpha=p["whiteningStrength"])
        field, _ = build_reference(
            cv.cvtColor(ref, cv.COLOR_BGR2RGB)[None].astype("f") / 255, params
        )
        if use_flat:
            source = np.uint8(
                np.clip(
                    source.astype("f")
                    * np.minimum(2.0, 0.96 / np.maximum(field[:, :, ::-1], 1 / 255)),
                    0,
                    255,
                )
            )
        else:
            fields, _ = process(
                cv.cvtColor(source, cv.COLOR_BGR2RGB).astype("f") / 255,
                "reference",
                p["whiteningTone"],
                params,
                field,
            )
            source = cv.cvtColor(encode_u8(fields["whitened_gray"]), cv.COLOR_GRAY2BGR)
    image = rotated(source, cfg["turn"])
    auto = mode == "automatic" and style == "smartPage"
    if not auto:
        image, mask = crop_page(image, mode, cfg)
    else:
        mask = None
    if not image.size:
        raise ValueError(tr("选框太小"))
    orientation = None
    if mode == "manual" and p["lockManualCropToA4"]:
        orientation = p.get("manualCropA4Orientation") or (
            "portrait" if image.shape[0] >= image.shape[1] else "landscape"
        )
    if style == "smartPage":
        image, notes = scan(
            cv.cvtColor(image, cv.COLOR_BGR2RGB),
            automatic=auto,
            manual=mode == "manual",
            manual_a4=orientation,
            flatten=p["smartFlatten"] and mask is None,
            strength=p["smartStrength"],
            strong=p["smartTone"] == "strong",
        )
        if notices is not None and mode == "manual":
            notices.extend(notes)
    elif style == "whiteEstimated":
        fields, _ = process(
            cv.cvtColor(image, cv.COLOR_BGR2RGB).astype("f") / 255,
            "estimated",
            p["whiteningTone"],
            Params(alpha=p["whiteningStrength"]),
        )
        image = encode_u8(fields["whitened_gray"])
    elif style == "scan":
        image = enhance(image, "bw")
    elif style in ("autoPaper", "homework"):
        lab = cv.cvtColor(image, cv.COLOR_BGR2LAB)
        light = lab[:, :, 0]
        gain = min(1.7, 245 / max(1, np.percentile(light[::5, ::5], 88)))
        bright = np.uint8(np.clip(light.astype("f") * gain, 0, 255))
        if style == "homework":
            bright = cv.addWeighted(
                bright, 0.65, cv.createCLAHE(1.6, (12, 12)).apply(bright), 0.35, 0
            )
        lab[:, :, 0] = bright
        image = cv.cvtColor(lab, cv.COLOR_LAB2BGR)
    if mask is not None:
        image[mask == 0] = 255
    if (
        mode in ("automatic", "paperContour", "vision")
        and style != "smartPage"
        and p["textDeskew"]
    ):
        gray = image if image.ndim == 2 else cv.cvtColor(image, cv.COLOR_BGR2GRAY)
        rows = guides(ink_ratio(gray))
        if rows:
            if image.ndim == 2:
                image = straighten(image, rows)[0]
            else:
                image = cv.merge([straighten(c, rows)[0] for c in cv.split(image)])
    if mode in ("automatic", "vision", "paperContour"):
        image = a4(image)
    elif orientation and style != "smartPage":
        image = stretch_a4(image, orientation)
    return image


def pdf_page(path):
    with Image.open(path) as im, io.BytesIO() as buf:
        im.convert("RGB").save(buf, "PDF", resolution=300)
        return buf.getvalue()


def export(paths, dest):
    """Preserve the original JPEG. OCR is used only for invisible PDF text."""
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas

    font = "STSong-Light"
    pdfmetrics.registerFont(UnicodeCIDFont(font))
    try:
        from rapidocr_onnxruntime import RapidOCR

        recognize = RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1)
    except Exception as error:
        print("OCR unavailable:", error, file=sys.stderr)
        recognize = None
    recognized = 0
    with io.BytesIO() as buf:
        pdf = Canvas(buf, pageCompression=1)
        for index, path in enumerate(paths):
            emit(type="progress", index=index + 1, total=len(paths))
            page = read_image(path)
            h, w = page.shape[:2]
            scale = 72 / 300
            pdf.setPageSize((w * scale, h * scale))
            pdf.drawImage(
                ImageReader(io.BytesIO(path.read_bytes())), 0, 0, w * scale, h * scale
            )
            rows = []
            if recognize is not None:
                try:
                    rows = recognize(page)[0] or []
                except Exception as error:
                    print("OCR failed:", error, file=sys.stderr)
            if rows:
                recognized += 1
            for box, text, score in rows:
                if not text.strip() or score < 0.5:
                    continue
                x, y = np.min(box, axis=0)
                right, bottom = np.max(box, axis=0)
                size = max(1.0, float(bottom - y) * scale * 0.86)
                line = pdf.beginText(float(x) * scale, float(h - bottom) * scale)
                line.setFont(font, size)
                line.setTextRenderMode(3)
                line.setHorizScale(
                    100
                    * float(right - x)
                    * scale
                    / max(0.1, pdfmetrics.stringWidth(text, font, size))
                )
                line.textOut(text)
                pdf.drawText(line)
            pdf.showPage()
        pdf.save()
        write_exclusive(dest, buf.getvalue())
    return recognized


def overlay(image, cfg, regions):
    pr = small(image).copy()
    h, w = pr.shape[:2]
    p = cfg["prefs"]
    if p["workflow"] == "book":
        for r in regions:
            pts = np.rint(np.asarray(r["outline"]) * [w, h]).astype("i")
            done = r.get("id")
            color = (85, 207, 76) if done else (255, 144, 15)
            cv.polylines(pr, [pts], True, (24, 24, 24), 5, cv.LINE_AA)
            cv.polylines(pr, [pts], True, color, 3, cv.LINE_AA)
            if done:
                x, y = pts.mean(axis=0).astype(int)
                cv.circle(pr, (x, y), 21, (32, 117, 30), -1)
                cv.polylines(
                    pr,
                    [np.array([(x - 11, y), (x - 4, y + 7), (x + 12, y - 8)], "i")],
                    False,
                    (255, 255, 255),
                    4,
                )
    elif p["cropEnabled"] and p["cropAlgorithm"] in ("manual", "freehand"):
        manual = p["cropAlgorithm"] == "manual"
        x, y, a, b = cfg["box"]
        pts = (
            [[x, y], [x + a, y], [x + a, y + b], [x, y + b]]
            if manual
            else cfg["outline"]
        )
        if len(pts) > 1:
            pts = np.rint(np.asarray(pts) * [w, h]).astype("i")
            cv.polylines(pr, [pts], True, (5, 5, 5), 4)
            cv.polylines(pr, [pts], True, (0, 214, 255), 2)
            if manual:
                for pt in pts:
                    cv.circle(pr, tuple(pt), 8, (0, 214, 255), -1)
    return pr


class Desktop:
    def __init__(self):
        self.camera = self.image = self.stream = self.cfg = None
        self.regions = []
        self.scanning = False
        self.last_book = 0
        self.events = queue.Queue()
        self.raw = None

    def source(self, item):
        if self.camera is not None:
            self.camera.release()
        self.camera = self.image = None
        if isinstance(item, int):
            cam = cv.VideoCapture(
                item, cv.CAP_DSHOW if sys.platform == "win32" else cv.CAP_ANY
            )
            if not cam.isOpened() and sys.platform == "win32":
                cam = cv.VideoCapture(item, cv.CAP_MSMF)
            if not cam.isOpened():
                emit(type="offline", message=tr("未发现摄像头，请切换设备或打开图片"))
                return
            cam.set(cv.CAP_PROP_FOURCC, cv.VideoWriter_fourcc(*"MJPG"))
            cam.set(cv.CAP_PROP_FRAME_WIDTH, 3840)
            cam.set(cv.CAP_PROP_FRAME_HEIGHT, 2160)
            cam.set(cv.CAP_PROP_FPS, 15)
            cam.set(cv.CAP_PROP_BUFFERSIZE, 1)
            self.camera = cam
        else:
            self.image = read_image(item)

    def settled(self):
        # DirectShow and V4L2 do not consistently expose focus state. Observe
        # motion and focus scores instead, retaining the best stable full frame.
        if self.camera is None:
            return self.image
        previous = None
        candidates = []
        start = time.monotonic()
        while time.monotonic() - start < 2.5:
            ok, frame = self.camera.read()
            if not ok:
                raise ValueError(tr("摄像头已断开"))
            reduced = small(frame, 900)
            sample = motion_sample(reduced)
            if previous is None or moved(sample, previous):
                candidates.clear()
            else:
                gray = cv.cvtColor(reduced, cv.COLOR_BGR2GRAY)
                score = cv.Laplacian(gray, cv.CV_32F).var()
                candidates.append((score, frame))
                candidates = candidates[-4:]
                if len(candidates) >= 3:
                    scores = [v[0] for v in candidates]
                    if max(scores) - min(scores) < max(2, 0.2 * max(scores)):
                        return max(candidates, key=lambda v: v[0])[1]
            previous = sample
        raise ValueError(tr("画面或对焦未稳定，请移开手并重拍"))

    def pause(self):
        self.scanning = False
        if self.stream:
            self.stream.barrier()
            self.stream.reset()
            self.stream.replace = None
            self.stream.rescan_complete = False
            self.regions = []
        self.forward()
        emit(type="paused")

    def forward(self):
        while not self.events.empty():
            event = self.events.get()
            if event["type"] == "error" and self.scanning:
                self.pause()
            if event["type"] == "preview":
                self.regions = event.pop("regions", [])
            if event["type"] == "complete" and event.get("replaced"):
                self.scanning = False
                emit(**event)
                self.pause()
                continue
            if event["type"] == "page":
                thumbnail = read_image(
                    self.stream.ledger.folder / (event["id"] + ".jpg")
                )
                event["thumb"] = encoded(small(thumbnail, 132))
            emit(**event)

    def command(self, cmd):
        action = cmd["cmd"]
        if "cfg" in cmd:
            self.cfg = cmd["cfg"]
        cfg = self.cfg
        if action == "language":
            set_language(cmd["code"])
        elif action == "source":
            self.source(cmd["source"])
        elif action == "control" and self.camera is None:
            emit(type="notice", message=tr("请先选择摄像头"))
        elif action == "control":
            key = getattr(cv, "CAP_PROP_" + cmd["key"])
            val = cmd["value"]
            if val in ("+", "-"):
                val = self.camera.get(key) + (1 if val == "+" else -1) * cmd.get(
                    "step", 1
                )
            ok = self.camera.set(key, float(val))
            emit(
                type="notice",
                message=f"{cmd['label']} {self.camera.get(key):g}"
                if ok
                else tr("当前设备不支持此项调节"),
            )
        elif action in ("capture", "preview", "calibrateWhite", "calibrateFlat"):
            if self.image is None:
                raise ValueError(tr("没有可用图像"))
            self.image = self.settled()
            if action.startswith("calibrate"):
                ref = Path(cmd["path"])
                ref.parent.mkdir(parents=True, exist_ok=True)
                tmp = ref.with_suffix(".part")
                tmp.write_bytes(jpg(self.image, 99))
                tmp.replace(ref)
                emit(type="saved", message=tr("白纸校准已保存，请换回文档"))
            elif action == "preview":
                emit(type="proof", image=encoded(process_page(self.image, cfg)))
            else:
                self.raw = (self.image, cfg)
                emit(
                    type="raw",
                    data=base64.b64encode(jpg(self.image, 98)).decode(),
                    folder=cmd["folder"],
                    pdf=cfg["prefs"]["smartPDF"],
                )
        elif action == "process":
            image, job = self.raw
            self.raw = None
            path = Path(cmd["path"])
            try:
                notes = []
                out = process_page(image, job, notes)
                write_exclusive(path, jpg(out))
                if job["prefs"]["smartPDF"]:
                    write_exclusive(path.with_suffix(".pdf"), pdf_page(path))
            except Exception as e:
                raise ValueError(tr("原片 {0} 已保留。{1}", path.name, e)) from e
            emit(type="saved", message=" · ".join([tr("已保存 ") + path.name, *notes]), path=str(path))
        elif action == "startBook":
            if self.stream is None:
                self.stream = Stream(cmd["folder"], lambda **p: self.events.put(p))
            if cmd.get("target"):
                self.stream.replace = (cmd["target"], cmd["side"])
            self.scanning = True
            emit(type="scanning")
        elif action == "pause":
            self.pause()
        elif action == "remove":
            self.stream.tasks.put(cmd["id"])
            self.stream.barrier()
            self.stream.done = [r for r in self.stream.done if r.get("id") != cmd["id"]]
            self.stream.submitted_at = float("inf")
            self.forward()
        elif action == "newBook":
            if self.stream:
                self.stream.close()
            self.stream = None
            self.regions = []
        elif action == "export":
            paths = [Path(p) for p in cmd["pages"]]
            dest = paths[0].parent / ("扫描-" + uuid.uuid4().hex[:10] + ".pdf")
            count = export(paths, dest)
            emit(
                type="pdf",
                path=str(dest),
                message=tr("已导出 {0} 页，OCR 处理 {1} 页", len(paths), count),
            )

    def frame(self):
        if self.camera is not None:
            ok, self.image = self.camera.read()
            if not ok:
                self.camera.release()
                self.camera = self.image = None
                if self.scanning:
                    self.pause()
                emit(type="offline", message=tr("摄像头已断开，请重新连接"))
        if self.image is None or not self.cfg:
            self.forward()
            return
        now = time.monotonic()
        turn = self.cfg["turn"]
        if self.scanning and now - self.last_book >= 0.13:
            p = self.cfg["prefs"]
            self.last_book = now
            self.stream.frame(
                dict(
                    time=now,
                    rotation=turn,
                    layout=p["bookLayout"],
                    mode=p["bookColor"],
                    longest=max(self.image.shape[:2]),
                ),
                jpg(self.image),
            )
        self.forward()
        frame = rotated(small(self.image, 1056), turn)
        h, w = self.image.shape[:2]
        emit(
            type="frame",
            image=encoded(overlay(frame, self.cfg, self.regions)),
            size=[h, w] if turn % 2 else [w, h],
        )


def main():
    cv.setNumThreads(3)
    requests = queue.Queue()

    def reader():
        try:
            for line in sys.stdin.buffer:
                requests.put(json.loads(line))
        finally:
            requests.put({"cmd": "quit"})

    threading.Thread(target=reader, daemon=True).start()
    adapter = Desktop()
    try:
        due = 0
        while True:
            try:
                if adapter.image is not None and time.monotonic() >= due:
                    raise queue.Empty
                cmd = requests.get(timeout=max(0, due - time.monotonic()))
                if cmd["cmd"] == "quit":
                    break
                adapter.command(cmd)
            except queue.Empty:
                try:
                    adapter.frame()
                except Exception as err:
                    if adapter.scanning:
                        adapter.pause()
                    emit(type="error", message=str(err)[:200])
                due = time.monotonic() + 0.06
            except Exception as err:
                emit(type="error", message=str(err)[:200])
    finally:
        if adapter.stream:
            adapter.stream.close()
        if adapter.camera is not None:
            adapter.camera.release()


if __name__ == "__main__":
    main()
