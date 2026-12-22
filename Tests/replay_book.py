"""Offline integration replay for the 720x1616 reference screen recording.
Usage: python Tests/replay_book.py APP VIDEO NEW_OUTPUT_FOLDER
Includes the phone's overlays; this is not a camera or OCR accuracy benchmark.
"""
import json
from pathlib import Path
import subprocess
import sys
import time

import cv2 as cv


def replay(app, video, out):
    worker = app / 'Contents/Resources/WhiteningRuntime/whiten-helper'
    cap = cv.VideoCapture(str(video))
    if not cap.isOpened() or (int(cap.get(3)), int(cap.get(4))) != (720, 1616):
        raise ValueError('Expected the original 720 × 1616 capture')
    out.mkdir()
    with subprocess.Popen([worker, '--book', out], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        def wait_for(event):
            for line in proc.stdout:
                payload = json.loads(line)
                if payload['type'] != 'preview':
                    print(payload['type'], payload.get('scene'), payload.get('id'), payload.get('message'))
                if payload['type'] == 'error':
                    raise RuntimeError(payload['message'])
                if payload['type'] == event:
                    return
            raise RuntimeError('Worker disconnected')

        def command(cmd, data=b'', **kwargs):
            proc.stdin.write(json.dumps(dict(cmd=cmd, **kwargs)).encode()+b'\n'+data)
            proc.stdin.flush()

        wait_for('ready')
        start = time.monotonic()
        for i in range(int(cap.get(cv.CAP_PROP_FRAME_COUNT))):
            if not cap.grab():
                break
            if i % 9:
                continue
            image = cv.rotate(cap.retrieve()[1][100:1110], cv.ROTATE_90_COUNTERCLOCKWISE)
            jpeg = cv.imencode('.jpg', image, [cv.IMWRITE_JPEG_QUALITY, 96])[1].tobytes()
            time.sleep(max(0, start+i/60-time.monotonic()))
            command('frame', jpeg, size=len(jpeg), time=i/60, rotation=0,
                    longest=1010, mode='gray', layout='book')
            wait_for('preview')
        command('pause')
        wait_for('paused')
        command('close')
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
    cap.release()
    print('Saved', len(list(out.glob('*.jpg'))), 'pages in', out)


if __name__ == '__main__':
    replay(*map(Path, sys.argv[1:]))
