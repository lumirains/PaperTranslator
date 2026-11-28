"""用图像生成模型产出 PaperTranslator 的图标源图（可执行文件），再打包成 icon.png / icon.ico。

用法：
    python scripts/generate_icon.py [参考图路径]

参考图默认取同系列的二次元圆形头像（Xunxi 的 icon.png），用来锚定画风。
生成需要账户里有可用的付费额度（图片生成按张计费，失败会返回 err_code 402）。

产物：
    app/assets/icon.png   1024x1024 RGBA，窗口标题栏 / 任务栏用
    app/assets/icon.ico   16/24/32/48/64/128/256 多尺寸，快捷方式 / 托盘用
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "app" / "assets"
CANVAS = 1024
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)

DEFAULT_REFERENCE = Path(
    r"D:\Projects\QQAgent\Xunxi-dev-package\Xunxi\resources\app\assets\icon.png"
)

PROMPT = (
    "An app icon for a desktop PDF paper reader and translation app, drawn in the style of "
    "Picture 1 (图1): a soft painterly anime chibi portrait badge with delicate linework, "
    "gentle airbrushed shading and a light pastel palette.\n\n"
    "Show a cute chibi girl with light silver-lavender hair in soft twin braids, big gentle eyes, "
    "warm blush, wearing a cream-white blouse with a terracotta-orange ribbon and thin round "
    "glasses, holding an open book against her chest. A small blank paper slip floats beside her, "
    "suggesting text being translated between languages.\n\n"
    "Frame her inside a clean circular cream-white (#F4EFE4) medallion with a thin "
    "terracotta-orange (#A9701F) rim; the medallion fills most of the square frame, centered and "
    "balanced, with a clear readable silhouette when shrunk small.\n\n"
    "Warm lamplight, palette of warm cream, beige and terracotta orange with muted blue-grey "
    "accents, subtle paper grain, crisp and clean.\n\n"
    "Place the medallion on a plain flat solid muted teal-blue background. Keep the image free of "
    "lettering, captions and watermarks."
)


def resolve_command(name: str) -> str:
    """mcode-tools 在 Windows 上是 .cmd 包装器，CreateProcess 不会自动补后缀。"""
    for candidate in (name, f"{name}.cmd", f"{name}.exe", f"{name}.bat"):
        found = shutil.which(candidate)
        if found:
            return found
    raise RuntimeError(f"找不到可执行命令：{name}")


def run(cmd: list[str]) -> str:
    cmd = [resolve_command(cmd[0]), *cmd[1:]]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"命令失败：{' '.join(cmd)}\n{proc.stderr.strip()}")
    return proc.stdout


def upload_reference(path: Path) -> str:
    out = run(["mcode-tools", "upload_temp_url", str(path)])
    return json.loads(out)["temp_url"]


def generate(reference: Path) -> tuple[str, str]:
    args = {
        "requests": [
            {
                "prompt": PROMPT,
                "reference_images": [
                    {"url": upload_reference(reference), "mime_type": "image/png"}
                ],
                "aspect_ratio": "1:1",
                "area": "1K",
                "n": 1,
                "output_format": "png",
                "output_file": "paper-translator-icon",
            }
        ]
    }
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    ) as fh:
        json.dump(args, fh, ensure_ascii=False)
        args_file = fh.name

    try:
        raw = run(
            ["mcode-tools", "connector", "call",
             "connector__matrix__generate_image", "--args-file", args_file]
        )
    finally:
        Path(args_file).unlink(missing_ok=True)

    payload = json.loads(raw)
    if payload.get("code") != 0 or not payload.get("success_items"):
        failed = payload.get("failed_items") or []
        detail = failed[0].get("error_msg") if failed else payload.get("message", "")
        raise RuntimeError(f"生成失败：{detail}")

    item = payload["success_items"][0]
    return item["node_id"], item["file_name"]


def download(node_id: str, target: Path) -> Path:
    url = json.loads(run(["mcode-tools", "get_asset_url", node_id]))["download_url"]
    with urllib.request.urlopen(url) as resp, target.open("wb") as out:
        out.write(resp.read())
    return target


def package(source: Path) -> tuple[Path, Path]:
    ASSETS.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as im:
        im = im.convert("RGBA")
        im.thumbnail((CANVAS, CANVAS), Image.LANCZOS)

        canvas = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
        canvas.paste(im, ((CANVAS - im.width) // 2, (CANVAS - im.height) // 2), im)

        png_out = ASSETS / "icon.png"
        canvas.save(png_out, "PNG")

        ico_out = ASSETS / "icon.ico"
        canvas.save(ico_out, "ICO", sizes=[(s, s) for s in ICO_SIZES])

    return png_out, ico_out


def main() -> int:
    reference = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_REFERENCE
    if not reference.is_file():
        print(f"找不到参考图：{reference}")
        return 1

    try:
        node_id, file_name = generate(reference)
    except RuntimeError as exc:
        print(f"✗ {exc}")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        source = download(node_id, Path(tmp) / file_name)
        png_out, ico_out = package(source)

    print(f"✓ 已生成 {png_out}")
    print(f"✓ 已生成 {ico_out}  尺寸：{', '.join(str(s) for s in ICO_SIZES)}")
    print(f"  源图 node_id: {node_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
