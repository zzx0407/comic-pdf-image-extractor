# Copyright (C) 2026 zzx0407
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import io
import os
import threading
from pathlib import Path

import pytest

fitz = pytest.importorskip("pymupdf")
Image = pytest.importorskip("PIL.Image")
ImageChops = pytest.importorskip("PIL.ImageChops")

from extractor import (  # noqa: E402
    PdfExtractionError,
    expand_pdf_paths,
    extract_pdf,
    natural_sort_key,
)


# ---------------------------------------------------------------------------
# 测试素材生成工具
# ---------------------------------------------------------------------------


def rgb_jpeg(color: tuple[int, int, int], size=(240, 360), quality=92) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "JPEG", quality=quality)
    return buffer.getvalue()


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def make_img2pdf_pdf(tmp_path: Path, name: str, files: list[tuple[str, bytes]]) -> Path:
    img2pdf = pytest.importorskip("img2pdf")
    paths: list[Path] = []
    for filename, data in files:
        target = tmp_path / f"_src_{filename}"
        target.write_bytes(data)
        paths.append(target)
    pdf_path = tmp_path / name
    pdf_path.write_bytes(img2pdf.convert([str(p) for p in paths]))
    return pdf_path


def read_rgb(path: Path) -> Image.Image:
    return Image.open(path).convert("RGB")


def images_equal(left: Image.Image, right: Image.Image) -> bool:
    if left.size != right.size:
        return False
    diff = ImageChops.difference(left.convert("RGBA"), right.convert("RGBA"))
    return diff.getbbox() is None


# ---------------------------------------------------------------------------
# 核心提取测试
# ---------------------------------------------------------------------------


def test_rgb_jpeg_is_bit_exact_and_numerically_ordered(tmp_path: Path):
    """RGB JPEG 必须原样字节输出，并按 0001…0012 排序。"""
    sources = [
        (f"p{i:02d}.jpg", rgb_jpeg((i * 17 % 256, i * 31 % 256, i * 47 % 256)))
        for i in range(1, 13)
    ]
    pdf = make_img2pdf_pdf(tmp_path, "漫画第2卷.pdf", sources)

    result = extract_pdf(pdf)

    assert result.output_dir == tmp_path / "漫画第2卷_images"
    assert result.page_count == 12
    assert result.image_count == 12
    assert result.embedded_count == 12
    assert result.rendered_pages == 0
    assert not result.cancelled
    assert [f.name for f in result.files] == [f"{i:04d}.jpg" for i in range(1, 13)]
    for extracted, (_, original) in zip(result.files, sources):
        assert extracted.path.read_bytes() == original
        assert extracted.source == "embedded"


def test_rgb_and_rgba_png_are_pixel_lossless(tmp_path: Path):
    """RGB PNG 像素无损；RGBA（Flate + SMask）合成透明通道后像素一致。"""
    rgb = Image.new("RGB", (240, 360), (20, 80, 200))
    rgba = Image.new("RGBA", (240, 360), (0, 0, 0, 0))
    for y in range(80, 260):
        for x in range(60, 180):
            rgba.putpixel((x, y), (200, 100, 50, 255))
    for y in range(100, 140):
        for x in range(80, 120):
            rgba.putpixel((x, y), (10, 20, 30, 128))

    pdf = make_img2pdf_pdf(
        tmp_path,
        "png测试.pdf",
        [("rgb.png", png_bytes(rgb)), ("rgba.png", png_bytes(rgba))],
    )
    result = extract_pdf(pdf)

    assert [f.name for f in result.files] == ["0001.png", "0002.png"]
    out_rgb = Image.open(result.files[0].path).convert("RGB")
    out_rgba = Image.open(result.files[1].path).convert("RGBA")
    assert images_equal(out_rgb, rgb)
    assert images_equal(out_rgba, rgba)


def test_jpeg2000_and_ccitt_become_lossless_png(tmp_path: Path):
    """JPX / CCITT G4 等非 JPEG 编码转为 PNG，解码像素与原图一致。"""
    b_w = Image.new("1", (240, 360), 1)
    for y in range(60, 300):
        for x in range(40, 200, 2):
            b_w.putpixel((x, y), 0)

    files: list[tuple[str, bytes]] = []
    g4_buffer = io.BytesIO()
    b_w.save(g4_buffer, "TIFF", compression="group4")
    files.append(("ccitt.tif", g4_buffer.getvalue()))

    jp2_supported = True
    try:
        jp2 = Image.new("RGB", (240, 360), (30, 160, 90))
        jp2_buffer = io.BytesIO()
        jp2.save(jp2_buffer, "JPEG2000", quality_mode="lossless")
        files.append(("jp2.jp2", jp2_buffer.getvalue()))
    except Exception:
        jp2_supported = False

    pdf = make_img2pdf_pdf(tmp_path, "编码测试.pdf", files)
    result = extract_pdf(pdf)
    assert [f.name for f in result.files] == ["0001.png", "0002.png"][: len(files)]

    ccitt_png = Image.open(result.files[0].path).convert("L")
    assert ccitt_png.size == b_w.size
    assert images_equal(ccitt_png, b_w.convert("L"))

    if jp2_supported:
        jp2_png = Image.open(result.files[1].path).convert("RGB")
        assert jp2_png.getpixel((10, 10)) == (30, 160, 90)


def test_cmyk_jpeg_is_converted_to_color_correct_png(tmp_path: Path):
    """CMYK JPEG 不直接输出原始流（避免看图软件色差/反色），转成颜色正确的 PNG。"""
    cmyk_buffer = io.BytesIO()
    Image.new("CMYK", (240, 360), (30, 150, 200, 10)).save(
        cmyk_buffer, "JPEG", quality=95
    )
    pdf = make_img2pdf_pdf(tmp_path, "cmyk.pdf", [("cmyk.jpg", cmyk_buffer.getvalue())])

    result = extract_pdf(pdf)
    assert [f.name for f in result.files] == ["0001.png"]
    out = Image.open(result.files[0].path).convert("RGB")
    assert out.size == (240, 360)

    # 与 PDF 页面渲染的中心像素对比，确认没有反色且颜色正确
    doc = fitz.open(pdf)
    pix = doc[0].get_pixmap(dpi=96, alpha=False)
    doc.close()
    rendered = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    center = (out.width // 2, out.height // 2)
    rendered_center = (rendered.width // 2, rendered.height // 2)
    got = out.getpixel(center)
    want = rendered.getpixel(rendered_center)
    assert all(abs(g - w) <= 6 for g, w in zip(got, want)), (got, want)
    assert got[0] > 150 and got[1] < 160  # 明显不是反色


def test_vector_page_uses_300dpi_render_fallback(tmp_path: Path):
    """图片页直接提取，无图页整页渲染 300 DPI PNG，编号仍连续。"""
    jpg1 = rgb_jpeg((220, 30, 40))
    jpg2 = rgb_jpeg((30, 40, 220))
    doc = fitz.open()
    page = doc.new_page(width=300, height=450)
    page.insert_image(fitz.Rect(0, 0, 300, 450), stream=jpg1, keep_proportion=False)
    page = doc.new_page(width=300, height=450)
    page.draw_rect(fitz.Rect(30, 30, 270, 420), color=(0, 0, 0), fill=(0.95, 0.85, 0.2))
    page.insert_text((70, 100), "VECTOR PAGE", fontsize=20)
    page = doc.new_page(width=300, height=450)
    page.insert_image(fitz.Rect(0, 0, 300, 450), stream=jpg2, keep_proportion=False)
    pdf = tmp_path / "混合页面.pdf"
    doc.save(pdf)
    doc.close()

    result = extract_pdf(pdf)

    assert [f.name for f in result.files] == ["0001.jpg", "0002.png", "0003.jpg"]
    assert [f.page for f in result.files] == [1, 2, 3]
    assert [f.source for f in result.files] == ["embedded", "rendered", "embedded"]
    assert result.rendered_pages == 1
    assert result.files[0].path.read_bytes() == jpg1

    rendered = Image.open(result.files[1].path).convert("RGB")
    # 300x450pt @300DPI = 1250x1875px
    assert rendered.size == (1250, 1875)
    pixel = rendered.getpixel((625, 900))
    assert pixel[0] > 200 and pixel[1] > 170  # 黄色块已被渲染出来


def test_page_with_multiple_images_in_drawing_order(tmp_path: Path):
    """同一页多张图片按绘制顺序提取，同页重复绘制同一 xref 只输出一次。"""
    top = rgb_jpeg((255, 0, 0))
    bottom = rgb_jpeg((0, 0, 255))
    doc = fitz.open()
    page = doc.new_page(width=300, height=600)
    page.insert_image(fitz.Rect(0, 0, 300, 300), stream=top, keep_proportion=False)
    page.insert_image(fitz.Rect(0, 300, 300, 600), stream=bottom, keep_proportion=False)
    # 重复绘制顶部图片（PDF 生成器会复用同一个 xref）
    page.insert_image(fitz.Rect(0, 0, 150, 150), stream=top, keep_proportion=False)
    pdf = tmp_path / "page_multi.pdf"
    doc.save(pdf)
    doc.close()

    result = extract_pdf(pdf)
    assert [f.name for f in result.files] == ["0001.jpg", "0002.jpg"]
    # 顶部画了两次（同一 xref），底部一张，共两个不同图片对象
    colors = [Image.open(f.path).convert("RGB").getpixel((5, 5)) for f in result.files]
    assert colors[0][0] > 180 and colors[0][2] < 100  # 顶部红色
    assert colors[1][2] > 180 and colors[1][0] < 100  # 底部蓝色


def test_output_folder_is_unique_on_repeat(tmp_path: Path):
    files = [("1.jpg", rgb_jpeg((10, 20, 30)))]
    pdf = make_img2pdf_pdf(tmp_path, "book.pdf", files)

    first = extract_pdf(pdf, output_root=tmp_path / "out")
    second = extract_pdf(pdf, output_root=tmp_path / "out")

    assert first.output_dir == tmp_path / "out" / "book_images"
    assert second.output_dir == tmp_path / "out" / "book_images_2"
    assert (first.output_dir / "0001.jpg").exists()
    assert (second.output_dir / "0001.jpg").exists()


def test_encrypted_and_corrupt_pdf_raise_readable_errors(tmp_path: Path):
    doc = fitz.open()
    page = doc.new_page(width=200, height=300)
    page.insert_text((20, 40), "secret")
    encrypted = tmp_path / "locked.pdf"
    doc.save(
        encrypted,
        encryption=fitz.PDF_ENCRYPT_AES_256,
        user_pw="secret",
        owner_pw="owner",
    )
    doc.close()

    with pytest.raises(PdfExtractionError) as info:
        extract_pdf(encrypted)
    assert "加密" in str(info.value)

    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"this is definitely not a pdf file")
    with pytest.raises(PdfExtractionError) as info2:
        extract_pdf(broken)
    assert "无法打开" in str(info2.value) or "损坏" in str(info2.value)


def test_cancel_stops_after_current_page_and_keeps_partial(tmp_path: Path):
    files = [(f"{i}.jpg", rgb_jpeg((i * 40, 80, 160))) for i in range(1, 5)]
    pdf = make_img2pdf_pdf(tmp_path, "cancel.pdf", files)

    event = threading.Event()
    event.set()
    pre = extract_pdf(pdf, cancel_event=event)
    assert pre.cancelled is True
    assert pre.image_count == 0
    assert pre.output_dir is None
    assert not (tmp_path / "cancel_images").exists()

    event2 = threading.Event()

    def on_progress(page_done: int, total: int, count: int) -> None:
        if page_done == 1:
            event2.set()

    partial = extract_pdf(pdf, progress=on_progress, cancel_event=event2)
    assert partial.cancelled is True
    assert partial.image_count == 1
    assert partial.output_dir is not None
    assert (partial.output_dir / "0001.jpg").exists()
    assert not (partial.output_dir / "0002.jpg").exists()


def test_expand_pdf_paths_and_natural_sort(tmp_path: Path):
    (tmp_path / "10.pdf").write_bytes(b"%PDF-1.4\n")
    (tmp_path / "2.pdf").write_bytes(b"%PDF-1.4\n")
    (tmp_path / "1.pdf").write_bytes(b"%PDF-1.4\n")
    sub = tmp_path / "第2卷"
    sub.mkdir()
    (sub / "第10话.PDF").write_bytes(b"%PDF-1.4\n")
    (sub / "第2话.PDF").write_bytes(b"%PDF-1.4\n")
    (tmp_path / "note.txt").write_text("ignore me", encoding="utf-8")

    found = expand_pdf_paths([tmp_path, tmp_path / "2.pdf", tmp_path / "missing.pdf"])
    names = [p.name for p in found]
    assert names.count("2.pdf") == 1
    assert "note.txt" not in names
    assert "第10话.PDF" in names and "第2话.PDF" in names
    # 同一文件夹内自然排序：1, 2, 10
    top_names = [p.name for p in found if p.parent == tmp_path]
    assert top_names == ["1.pdf", "2.pdf", "10.pdf"]
    sub_names = [p.name for p in found if p.parent == sub]
    assert sub_names == ["第2话.PDF", "第10话.PDF"]

    assert natural_sort_key("第2卷.pdf") < natural_sort_key("第10卷.pdf")
    assert natural_sort_key("vol 9") < natural_sort_key("vol 10")
