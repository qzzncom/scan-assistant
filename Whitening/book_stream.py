"""Local continuous scan worker. JPEG payloads follow one JSON header each.
The camera drives preview; a separate FIFO commits high-resolution captures.
"""
from locale_text import set_language, tr
from collections import deque
from dataclasses import dataclass
from pathlib import Path
import json
import queue
import sys
import threading
import uuid

import cv2 as cv
import numpy as np

from book_geometry import BookGeometry, enhance
from book_match import BLANK_PAGE, PageIndex, describe, quality, better


def decode(data, rotation, reduced=1):
    flags = {1: cv.IMREAD_COLOR, 2: cv.IMREAD_REDUCED_COLOR_2,
             4: cv.IMREAD_REDUCED_COLOR_4}[reduced]
    img = cv.imdecode(np.frombuffer(data, np.uint8), flags | cv.IMREAD_IGNORE_ORIENTATION)
    if img is None:
        raise ValueError(tr("无法读取相机画面"))
    if rotation:
        img = cv.rotate(img, [None, cv.ROTATE_90_CLOCKWISE, cv.ROTATE_180,
                              cv.ROTATE_90_COUNTERCLOCKWISE][rotation])
    return img


def small(img, limit=1080):
    scale = limit / max(img.shape[:2])
    return img if scale >= 1 else cv.resize(img, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)


def outline(page):
    return np.clip(np.asarray(page.outline, dtype=float), 0, 1).round(5).tolist()


def motion_sample(img):
    gray = cv.cvtColor(img, cv.COLOR_BGR2GRAY)
    return cv.resize(gray, (192, 128), interpolation=cv.INTER_AREA).astype('f')


def moved(a, b):
    # Remove global brightness drift, but detect a page turn even on just one side.
    d = a - b
    diff = np.abs(d - d.mean())
    return (diff.mean() > 7.0 or (diff > 22).mean() > .08 or
            cv.blur(diff, (22, 20)).max() > 27)


def rank_frame(image, regions):
    """Rank detail and clipping on each page, without rewarding a sharp desk."""
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    h, w = gray.shape
    scores = []
    for region in regions or [None]:
        if region is None:
            patch = gray
        else:
            points = np.asarray(region) * [w, h]
            x, y = points.min(axis=0)
            dx, dy = np.ptp(points, axis=0)
            patch = gray[int(y+.1*dy):int(y+.9*dy), int(x+.1*dx):int(x+.9*dx)]
        if patch.size < 64:
            continue
        energy = cv.Laplacian(patch, cv.CV_32F).var()
        clipped = (patch >= 254).mean() + (patch <= 3).mean()
        scores.append(np.log1p(energy) - 1.7*clipped - max(0, 105-patch.mean())*.012)
    return float(np.mean(scores)) if scores else 0.


@dataclass
class Frame:
    stamp: float
    jpeg: bytes
    low: np.ndarray
    score: float
    rotation: int


@dataclass
class Job:
    scene: int
    frame: Frame
    config: dict
    replace: tuple | None
    backup: Frame | None = None


def save(path, data):
    temp = path.with_name('.' + path.name + '.part')
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class Ledger:
    """Owned by the single high-resolution worker, including edits and pause barriers."""
    def __init__(self, folder, emit):
        self.folder = Path(folder)
        (self.folder / '原片').mkdir(exist_ok=True)
        self.emit = emit
        self.index = PageIndex()
        self.scores = {}
        self.last_number = 0

    def remove(self, key):
        if key not in self.scores:
            return
        archive = self.folder / '已移除'
        archive.mkdir(exist_ok=True)
        (self.folder / (key+'.jpg')).rename(archive / (key+'.jpg'))
        self.index.remove(key)
        self.scores.pop(key)
        self.emit(type='removed', id=key)

    def commit(self, job, pages):
        if not pages or (job.config['layout'] == 'book' and len(pages) != 2):
            return [], tr("纸边不完整，请拍全页面并放稳")
        blocked = next((p.blocked for p in pages if p.blocked), '')
        if blocked:
            return [], blocked
        selected = list(enumerate(pages))
        if job.replace:
            key, side = job.replace
            if key not in self.scores:
                return [], tr("重扫目标已移除")
            if len(pages) == 1:
                side = 0
            if side >= len(pages):
                return [], tr("请将原页放回原位置")
            selected = [(side, pages[side])]
        # Check the complete spread before adding either half to the reading order.
        candidate = []
        for side, page in selected:
            preview = page.render(job.frame.low)
            _, reason = quality(preview)
            if reason == BLANK_PAGE and len(selected) > 1:
                # A blank facing page must not prevent collecting the other side.
                continue
            if reason:
                return [], tr("未看清页面内容") if reason == BLANK_PAGE else reason
            desc = describe(preview)
            previous = self.index.find(desc)
            if job.replace and previous and previous != key:
                return [], tr("当前是已收录的另一页，请换回重扫页")
            candidate.append((side, page, desc, previous))

        if not candidate:
            return [], tr("未看清页面内容")
        full = decode(job.frame.jpeg, job.frame.rotation)
        ready = []
        for side, page, desc, previous in candidate:
            crop = page.render(full)
            score, reason = quality(small(crop, 1500))
            if reason:
                return [], tr("未看清页面内容") if reason == BLANK_PAGE else reason
            ready.append((side, page, desc, previous, crop, float(score)))
        del full
        raw = None
        accepted = []
        for side, page, desc, previous, crop, score in ready:
            old = job.replace[0] if job.replace else previous
            if not old or job.replace or better(score, self.scores[old]):
                result = enhance(crop, job.config['mode'])
                ok, encoded = cv.imencode('.jpg', result, [cv.IMWRITE_JPEG_QUALITY, 97])
                if not ok:
                    raise OSError(tr("无法编码页面"))
                if raw is None:
                    raw = uuid.uuid4().hex + '.jpg'
                    save(self.folder / '原片' / raw, job.frame.jpeg)
                if not old:
                    self.last_number += 1
                key = old or f'{self.last_number:04d}'
                save(self.folder / (key + '.jpg'), encoded.tobytes())
                self.index.put(key, desc)
                self.scores[key] = score
                self.emit(type='page', id=key, side=side, scene=job.scene,
                          outline=outline(page), raw=raw, replaced=bool(old))
            else:
                key = old
            accepted.append(dict(id=key, outline=outline(page)))
        return accepted, tr("已收录，可以翻页") if raw else tr("本页已收录，可以翻页")


class Stream:
    def __init__(self, folder, emit, geometry=None):
        cv.setNumThreads(3)
        self.emit = emit
        self.geometry = geometry or BookGeometry()
        self.ledger = Ledger(folder, emit)
        self.tasks = queue.Queue()
        self.finished = queue.Queue()
        self.pending = set()
        self.replace = None
        self.rescan_complete = False
        self.scene = 0
        self.previous = None
        self.last_stamp = None
        self.last_config = None
        self.window = deque(maxlen=6)
        self.reset()
        self.worker = threading.Thread(target=self.process, daemon=True)
        self.worker.start()

    def reset(self):
        self.scene += 1
        self.window.clear()
        self.anchor = None
        self.done = []
        self.note = ''
        self.submitted_at = None
        self.last_rank = -np.inf
        self.retry = 0

    def process(self):
        while True:
            task = self.tasks.get()
            try:
                if task is None:
                    return
                if isinstance(task, str):
                    self.ledger.remove(task)
                    continue
                pages = self.geometry.detect(task.frame.low, task.config['layout'])
                if task.backup is not None and (not pages or any(p.blocked for p in pages)):
                    # An edge or spine can be lost by one otherwise sharp sample.
                    # Only try another independently stable, unobstructed sample.
                    alternate = self.geometry.detect(task.backup.low, task.config['layout'])
                    if alternate and not any(p.blocked for p in alternate):
                        task.frame, pages = task.backup, alternate
                saved, note = self.ledger.commit(task, pages)
                self.finished.put((task, saved, note))
                self.emit(type='complete', scene=task.scene, regions=saved,
                          message=note, replaced=bool(task.replace and saved))
            except Exception as error:
                if isinstance(task, Job):
                    self.finished.put((task, [], str(error)))
                self.emit(type='error', message=tr("处理失败：") + str(error)[:240])
            finally:
                self.tasks.task_done()

    def receive(self):
        while True:
            try:
                job, saved, note = self.finished.get_nowait()
            except queue.Empty:
                break
            self.pending.discard(job.scene)
            if job.replace and saved:
                self.replace = None
                self.rescan_complete = True
            if self.scene == job.scene:
                self.done, self.note = saved, note
                self.retry = 0 if saved else self.retry+1

    def barrier(self):
        self.tasks.join()
        self.receive()

    def close(self):
        self.tasks.put(None)
        self.worker.join()

    def frame(self, msg, data):
        self.receive()
        stamp, rotation = msg['time'], msg['rotation']
        config = dict(layout=msg['layout'], mode=msg['mode'], rotation=rotation)
        if self.last_config != config or self.last_stamp is None or stamp-self.last_stamp > .7:
            self.reset()
            self.previous = None
        self.last_stamp = stamp
        self.last_config = config
        longest = msg['longest']
        reduced = 4 if longest >= 3600 else (2 if longest >= 1800 else 1)
        low = small(decode(data, rotation, reduced))
        pages = self.geometry.preview(low, config['layout'])
        outlines = [outline(p) for p in pages]
        blocked = next((p.blocked for p in pages if p.blocked), '')
        sample = motion_sample(low)
        motion = (self.previous is None or moved(sample, self.previous) or
                  (self.anchor is not None and moved(sample, self.anchor)))
        self.previous = sample
        note = ''
        if msg.get('focus'):
            note = tr("等待对焦稳定…")
        elif motion:
            note = tr("正在翻页，等待画面稳定…")
        elif blocked:
            note = blocked
        elif not pages:
            note = tr("寻找纸张边缘…")
        if note:
            self.reset()
        else:
            if self.anchor is None:
                self.anchor = sample
            self.window.append(Frame(stamp, data, low, rank_frame(low, outlines), rotation))
            ranked = sorted(self.window, key=lambda f: f.score, reverse=True)
            best = ranked[0]
            stable = len(self.window) >= 3 and stamp - self.window[0].stamp >= .29
            if len(self.window) == self.window.maxlen:
                stable = True
            elapsed = stamp-self.submitted_at if self.submitted_at is not None else np.inf
            # Periodic re-check catches a subtle content change even without a large motion event.
            due = (elapsed >= 8 or (self.done and elapsed >= 1.3 and best.score > self.last_rank+.055)
                   or (not self.done and elapsed >= min(3, .7 + .35*self.retry)))
            if (stable and due and not self.rescan_complete and self.scene not in self.pending and len(self.pending) < 3
                    and not (self.replace and self.pending)):
                self.pending.add(self.scene)
                self.tasks.put(Job(self.scene, best, config, self.replace, ranked[1]))
                self.submitted_at, self.last_rank = stamp, best.score
                self.window.clear()
            if self.done:
                note = self.note
            elif self.scene in self.pending:
                note = tr("正在展平并比对内容…")
            elif len(self.pending) >= 3:
                note = tr("正在保存前面的页面，请稍候…")
            else:
                note = self.note or (tr("请放稳页面…") if pages else tr("寻找纸张边缘…"))
        regions = self.done or [dict(outline=o) for o in outlines]
        self.emit(type='preview', regions=regions, scene=self.scene, message=note,
                  pending=len(self.pending))


def main(folder):
    lock = threading.Lock()
    def emit(**payload):
        with lock:
            print(json.dumps(payload, ensure_ascii=False, allow_nan=False), flush=True)
    stream = Stream(folder, emit)
    emit(type='ready')
    try:
        src = sys.stdin.buffer
        while line := src.readline():
            msg = json.loads(line)
            cmd = msg['cmd']
            if cmd == 'language':
                set_language(msg['id'])
            elif cmd == 'frame':
                size = msg['size']
                if not 0 < size < 48_000_000:
                    raise ValueError(tr("无效帧大小"))
                data = src.read(size)
                if len(data) != size:
                    break
                try:
                    stream.frame(msg, data)
                except Exception as error:
                    stream.reset()
                    emit(type='error', message=tr("识别失败：") + str(error)[:240])
                    emit(type='preview', regions=[], scene=stream.scene, message=tr("等待下一帧"))
            elif cmd == 'pause':
                stream.barrier()
                stream.reset()
                stream.replace = None
                stream.rescan_complete = False
                emit(type='paused')
            elif cmd == 'remove':
                stream.tasks.put(msg['id'])
                stream.barrier()
                # Leave a deleted stationary page unarmed until it moves.
                stream.done = [r for r in stream.done if r.get('id') != msg['id']]
                stream.submitted_at = float('inf')
            elif cmd == 'rescan':
                stream.barrier()
                stream.reset()
                stream.replace = (msg['id'], msg['side'])
            elif cmd == 'close':
                break
    finally:
        stream.close()


if __name__ == '__main__':
    main(sys.argv[1])
