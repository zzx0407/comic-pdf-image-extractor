# Copyright (C) 2026 zzx0407
# SPDX-License-Identifier: AGPL-3.0-or-later

"""生成应用图标 assets/icon.ico（开发工具脚本，不影响主程序）。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def build_icon(size: int = 1024) -> Image.Image:
    scale = 4  # 超采样后缩小，获得平滑边缘
    s = size * scale
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # 蓝色圆角底板（垂直渐变）
    gradient = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    top = (59, 130, 246)
    bottom = (29, 78, 216)
    px = gradient.load()
    for y in range(s):
        t = y / max(1, s - 1)
        color = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3)) + (255,)
        for x in range(s):
            px[x, y] = color
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (int(s * 0.055), int(s * 0.055), int(s * 0.945), int(s * 0.945)),
        radius=int(s * 0.215),
        fill=255,
    )
    canvas.paste(gradient, (0, 0), mask)
    draw = ImageDraw.Draw(canvas)

    def p(v: float) -> int:
        return int(round(v * s))

    # 后层纸张
    draw.rounded_rectangle(
        (p(0.31), p(0.24), p(0.75), p(0.86)), radius=p(0.035), fill=(219, 234, 254, 210)
    )
    # 前层白纸与折角
    draw.rounded_rectangle(
        (p(0.235), p(0.155), p(0.665), p(0.835)), radius=p(0.04), fill=(255, 255, 255, 255)
    )
    draw.polygon(
        [(p(0.555), p(0.155)), (p(0.665), p(0.265)), (p(0.555), p(0.265))],
        fill=(191, 219, 254, 255),
    )
    # 图片区域：圆角蓝底 + 太阳 + 山峰
    pic_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    pic = ImageDraw.Draw(pic_layer)
    pic.rounded_rectangle((p(0.305), p(0.385), p(0.595), p(0.60)), radius=p(0.04), fill=(37, 99, 235, 255))
    pic.ellipse((p(0.505), p(0.425), p(0.56), p(0.48)), fill=(253, 230, 138, 255))
    pic.polygon(
        [(p(0.305), p(0.60)), (p(0.40), p(0.475)), (p(0.465), p(0.548)), (p(0.505), p(0.505)), (p(0.595), p(0.60))],
        fill=(255, 255, 255, 255),
    )
    pic_mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(pic_mask).rounded_rectangle(
        (p(0.305), p(0.385), p(0.595), p(0.60)), radius=p(0.04), fill=255
    )
    canvas.paste(pic_layer, (0, 0), pic_mask)
    draw = ImageDraw.Draw(canvas)

    # 两条“文字/页面”线条
    draw.rounded_rectangle((p(0.31), p(0.665), p(0.555), p(0.705)), radius=p(0.02), fill=(203, 213, 225, 255))
    draw.rounded_rectangle((p(0.31), p(0.745), p(0.49), p(0.785)), radius=p(0.02), fill=(203, 213, 225, 255))

    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    out_dir = root / "assets"
    out_dir.mkdir(exist_ok=True)
    icon = build_icon(1024)
    png_path = out_dir / "icon.png"
    ico_path = out_dir / "icon.ico"
    icon.save(png_path, "PNG")
    icon.save(
        ico_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"generated {ico_path} ({ico_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
