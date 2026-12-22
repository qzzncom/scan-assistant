"""Exercise the local processing stack without opening a camera or user files."""

import tempfile
from pathlib import Path

import cv2 as cv
import numpy as np
from book_geometry import BookGeometry
from desktop_worker import export, jpg, read_image


def main():
    BookGeometry()
    sheet = np.full((800, 1200, 3), 255, np.uint8)
    cv.putText(
        sheet, "Scanner 2026", (120, 420), cv.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 6
    )
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / "测试.jpg"
        image.write_bytes(jpg(sheet))
        if read_image(image).shape != sheet.shape:
            raise RuntimeError("JPEG round trip failed")
        pdf = Path(tmp) / "测试.pdf"
        if export([image], pdf) != 1 or not pdf.read_bytes().startswith(b"%PDF-"):
            raise RuntimeError("OCR/PDF check failed")
        from organize_export import math_models, structured

        math_models()
        structured(Path(tmp), [dict(file=str(image), w=1200, h=800, lines=[])])
    print(
        "OK - OpenCV, Flattener, RapidOCR, PDF, DOCX, XLSX and math models. No camera accessed."
    )


if __name__ == "__main__":
    main()
