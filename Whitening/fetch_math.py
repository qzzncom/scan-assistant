"""Build-time only. Check the offline OCR asset bundle, fetching missing files."""

import hashlib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "MathModels"
FILES = {
    "decoder.onnx": "bd695497bf1b22279b7626f5916c79226e1e244c84355f8da7edfd2d921d0072",
    "encoder.onnx": "01bf5dc25539ca0cd5b1bd29296ea495977a6ba5f629dc4178277809d26e5e7d",
    "image_resizer.onnx": "e0b075c39700f64d50400f39c8fc186bbb3b5d84d31864008313f376603aca9d",
    "tokenizer.json": "1dc27b18d6a518d0d5ff3f4bb7bd98521fe80ad39e5b2a246d4109f1bb9d5019",
}


def check():
    ROOT.mkdir(exist_ok=True)
    for name, sha in FILES.items():
        path = ROOT / name
        if not path.exists():
            tmp = path.with_suffix(".download")
            urllib.request.urlretrieve(
                "https://github.com/RapidAI/RapidLaTeXOCR/releases/download/v0.0.0/"
                + name,
                tmp,
            )
            if hashlib.sha256(tmp.read_bytes()).hexdigest() != sha:
                raise ValueError(name)
            tmp.replace(path)
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError(name)


if __name__ == "__main__":
    check()
