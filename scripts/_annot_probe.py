"""实验：验证 PDF 图片注释（Stamp + Image XObject）能否被 PDFium 渲染。

如果 PDFium 能画出来，Edge 的 PDF 阅读器大概率也能显示，
这样便签就能作为「PDF 原生注释」存在，而不是烧进页面的像素。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
)

PDF = ROOT / "Learning Transferable Visual Models From Natural Language Supervision.pdf"
PNG = ROOT / "sample_output" / "style_note.png"
OUT_PDF = ROOT / "sample_output" / "annot_probe.pdf"
OUT_PNG = ROOT / "sample_output" / "annot_probe.png"


def image_xobject(writer, image: Image.Image) -> DecodedStreamObject:
    """PNG(Flate) + SMask，保留圆角处的透明。

    JPEG 没有 alpha 通道，透明区域会被压成黑色，所以这里必须走 Flate + SMask。
    """
    import zlib

    rgba = image.convert("RGBA")
    width, height = rgba.size
    r, g, b, alpha = rgba.split()
    rgb = Image.merge("RGB", (r, g, b))

    stream = DecodedStreamObject()
    stream.set_data(zlib.compress(rgb.tobytes(), 6))
    stream[NameObject("/Type")] = NameObject("/XObject")
    stream[NameObject("/Subtype")] = NameObject("/Image")
    stream[NameObject("/Width")] = NumberObject(width)
    stream[NameObject("/Height")] = NumberObject(height)
    stream[NameObject("/ColorSpace")] = NameObject("/DeviceRGB")
    stream[NameObject("/BitsPerComponent")] = NumberObject(8)
    stream[NameObject("/Filter")] = NameObject("/FlateDecode")

    if alpha.getextrema() != (255, 255):
        smask = DecodedStreamObject()
        smask.set_data(zlib.compress(alpha.tobytes(), 6))
        smask[NameObject("/Type")] = NameObject("/XObject")
        smask[NameObject("/Subtype")] = NameObject("/Image")
        smask[NameObject("/Width")] = NumberObject(width)
        smask[NameObject("/Height")] = NumberObject(height)
        smask[NameObject("/ColorSpace")] = NameObject("/DeviceGray")
        smask[NameObject("/BitsPerComponent")] = NumberObject(8)
        smask[NameObject("/Filter")] = NameObject("/FlateDecode")
        stream[NameObject("/SMask")] = writer._add_object(smask)

    return stream


def main() -> int:
    if not PDF.exists() or not PNG.exists():
        print("缺少测试素材")
        return 1

    image = Image.open(PNG)
    writer = PdfWriter(clone_from=str(PDF))
    page = writer.pages[0]

    rect = (330.0, 300.0, 530.0, 420.0)  # left, bottom, right, top
    width = rect[2] - rect[0]
    height = rect[3] - rect[1]

    # Appearance stream：把图片铺满 annotation 矩形
    appearance = DecodedStreamObject()
    appearance.set_data(f"q {width} 0 0 {height} 0 0 cm /Im0 Do Q".encode())
    appearance[NameObject("/Type")] = NameObject("/XObject")
    appearance[NameObject("/Subtype")] = NameObject("/Form")
    appearance[NameObject("/BBox")] = ArrayObject(
        [FloatObject(0), FloatObject(0), FloatObject(width), FloatObject(height)]
    )
    # XObject 与 appearance stream 必须是间接对象，否则资源引用拿不到实体
    image_ref = writer._add_object(image_xobject(writer, image))
    resources = DictionaryObject()
    resources[NameObject("/XObject")] = DictionaryObject({NameObject("/Im0"): image_ref})
    appearance[NameObject("/Resources")] = resources
    appearance_ref = writer._add_object(appearance)

    annot = DictionaryObject()
    annot[NameObject("/Type")] = NameObject("/Annot")
    annot[NameObject("/Subtype")] = NameObject("/Stamp")
    annot[NameObject("/Name")] = NameObject("/Draft")
    annot[NameObject("/Rect")] = ArrayObject([FloatObject(v) for v in rect])
    annot[NameObject("/F")] = NumberObject(4)  # Print
    annot[NameObject("/AP")] = DictionaryObject({NameObject("/N"): appearance_ref})

    annot_ref = writer._add_object(annot)
    existing = page.get("/Annots")
    if existing is None:
        page[NameObject("/Annots")] = ArrayObject([annot_ref])
    else:
        existing.append(annot_ref)

    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_PDF, "wb") as handle:
        writer.write(handle)
    print(f"已写入 {OUT_PDF}")

    document = pdfium.PdfDocument(str(OUT_PDF))
    print(f"页数 {len(document)}")
    rendered = document[0].render(scale=110 / 72).to_pil().convert("RGB")
    rendered.save(OUT_PNG)
    print(f"已渲染 {OUT_PNG}")

    # 粗略判断注释区域是否出现暖色（便签是浅黄底）
    crop = rendered.crop(
        (
            int(rect[0] * 110 / 72),
            int((792 - rect[3]) * 110 / 72),
            int(rect[2] * 110 / 72),
            int((792 - rect[1]) * 110 / 72),
        )
    )
    pixels = list(crop.getdata())
    warm = sum(1 for r, g, b in pixels if r > 235 and g > 220 and b > 170)
    ratio = warm / max(1, len(pixels))
    print(f"注释区域暖色占比 {ratio:.2%}")
    print("结论：" + ("PDFium 能渲染图片注释" if ratio > 0.15 else "PDFium 未渲染图片注释"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
