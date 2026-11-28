"""把生成好的图标源图打包成应用用的 icon.png 与 icon.ico。

用法：
    python scripts/build_icon.py <源图路径>

源图建议 ≥512px 的 PNG（透明底最佳）。输出：
    app/assets/icon.png   1024x1024 RGBA，窗口标题栏 / 任务栏用
    app/assets/icon.ico   16/24/32/48/64/128/256 多尺寸，快捷方式 / 托盘用
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "app" / "assets"
CANVAS = 1024
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2

    src = Path(sys.argv[1]).resolve()
    if not src.is_file():
        print(f"找不到源图：{src}")
        return 1

    ASSETS.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as im:
        im = im.convert("RGBA")
        im.thumbnail((CANVAS, CANVAS), Image.LANCZOS)

        # 正方形透明画布居中，避免非正方形源图在标题栏被拉伸
        canvas = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
        canvas.paste(im, ((CANVAS - im.width) // 2, (CANVAS - im.height) // 2), im)

        png_out = ASSETS / "icon.png"
        canvas.save(png_out, "PNG")

        ico_out = ASSETS / "icon.ico"
        canvas.save(ico_out, "ICO", sizes=[(s, s) for s in ICO_SIZES])

    print(f"已生成 {png_out}")
    print(f"已生成 {ico_out}  尺寸：{', '.join(str(s) for s in ICO_SIZES)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
