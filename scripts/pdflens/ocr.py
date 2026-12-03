"""OCR fallback for pages without a usable text layer.

Backend ladder, tried in order and recorded in the output so a reviewer knows
exactly which path produced the text:

1. ``PDFLENS_OCR_CMD`` - an operator-supplied command template, e.g.
   ``myocr --image {image} --lang {lang} --out {out}``.  This is the hook the
   execution platform's own OCR tool plugs into.
2. ``pytesseract`` if both the python package and the tesseract binary exist.
3. ``tesseract`` CLI on PATH.
4. nothing - the page image is still written out and the block is tagged
   ``ocr_unavailable`` instead of being filled with guessed text.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess

from .util import ensure_dir


def _render(page, path: str, dpi: int = 300) -> bool:
    try:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        pix.save(path)
        return True
    except Exception:
        return False


def _run_cmd(template: str, image: str, lang: str, workdir: str) -> tuple:
    out_txt = os.path.join(workdir, "ocr_cmd_out.txt")
    cmd = template.format(image=image, lang=lang, out=out_txt)
    # on Windows the path separators must survive the split, so posix=False
    argv = shlex.split(cmd, posix=(os.name != "nt"))
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=300)
    except Exception as exc:
        return None, f"ocr_cmd_failed:{exc}"
    if os.path.exists(out_txt):
        with open(out_txt, encoding="utf-8", errors="replace") as fh:
            return fh.read(), "ocr_cmd"
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout, "ocr_cmd_stdout"
    return None, f"ocr_cmd_rc{proc.returncode}"


def ocr_page(page, pno: int, workdir: str, lang: str = "eng") -> dict:
    ensure_dir(workdir)
    img = os.path.join(workdir, f"page-{pno:03d}.png")
    if not _render(page, img):
        return {"status": "failed", "reason": "page render failed", "image": None, "text": "", "method": None}

    template = os.environ.get("PDFLENS_OCR_CMD", "").strip()
    if template:
        text, method = _run_cmd(template, img, lang, workdir)
        if text:
            return {"status": "ok", "method": method, "text": text, "image": img,
                    "confidence": None, "note": "operator supplied OCR command"}

    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore

        data = pytesseract.image_to_data(Image.open(img), lang=lang,
                                         output_type=pytesseract.Output.DICT)
        words, confs, boxes = [], [], []
        for i, w in enumerate(data.get("text", [])):
            if w and w.strip():
                words.append(w)
                confs.append(float(data["conf"][i]))
                boxes.append([data["left"][i], data["top"][i],
                              data["left"][i] + data["width"][i], data["top"][i] + data["height"][i]])
        text = " ".join(words)
        conf = round(sum(confs) / len(confs) / 100.0, 3) if confs else None
        if text.strip():
            return {"status": "ok", "method": "pytesseract", "text": text, "image": img,
                    "confidence": conf, "word_boxes": boxes[:4000],
                    "note": "word boxes are in raster pixels at 300 dpi, not PDF points"}
    except Exception as exc:
        pytesseract_err = str(exc)
    else:
        pytesseract_err = "pytesseract produced no text"

    if shutil.which("tesseract"):
        out_base = os.path.join(workdir, f"page-{pno:03d}_ocr")
        try:
            subprocess.run(["tesseract", img, out_base, "-l", lang],
                           capture_output=True, text=True, timeout=300)
            txt_path = out_base + ".txt"
            if os.path.exists(txt_path):
                with open(txt_path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                if text.strip():
                    return {"status": "ok", "method": "tesseract_cli", "text": text,
                            "image": img, "confidence": None}
        except Exception:
            pass

    return {
        "status": "unavailable",
        "method": None,
        "text": "",
        "image": img,
        "confidence": None,
        "reason": "no OCR backend available; page image is saved for an external OCR tool",
        "detail": pytesseract_err,
    }


def ocr_lines_to_blocks(text: str, pno: int, page_w: float, page_h: float, conf: float | None) -> list:
    """Turn flat OCR text into pseudo-blocks with an honest low confidence."""
    blocks = []
    buf = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            if buf:
                blocks.append(" ".join(buf))
                buf = []
            continue
        buf.append(line.strip())
    if buf:
        blocks.append(" ".join(buf))
    out = []
    h = page_h / max(1, len(blocks))
    for i, t in enumerate(blocks):
        out.append({
            "id": f"ocr-{pno}-{i + 1}",
            "page": pno,
            "bbox": [0.0, round(i * h, 1), round(page_w, 1), round((i + 1) * h, 1)],
            "text": t,
            "lines": [],
            "size": 0.0,
            "bold": False,
            "italic": False,
            "mono": False,
            "n_lines": 1,
            "role": "body",
            "col": 0,
            "band": 0,
            "spanning": False,
            "notes": ["ocr_text_no_glyph_geometry"],
            "confidence": conf if conf is not None else 0.5,
            "source": "ocr",
        })
    return out
