# Copyright (C) 2026 zzx0407
# SPDX-License-Identifier: AGPL-3.0-or-later

"""GUI 逻辑集成测试（需要可用的 Tk 显示环境；无显示时自动跳过）。"""
from __future__ import annotations

import io
import time
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")
Image = pytest.importorskip("PIL.Image")

import app  # noqa: E402
from extractor import natural_sort_key  # noqa: E402


def make_jpeg(color=(200, 60, 50)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (120, 180), color).save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def make_pdf(path: Path, pages: int = 2, colors=None) -> Path:
    import pymupdf as fitz

    doc = fitz.open()
    for index in range(pages):
        color = colors[index] if colors else (index * 40 % 255, 80, 170)
        page = doc.new_page(width=240, height=360)
        page.insert_image(
            fitz.Rect(0, 0, 240, 360),
            stream=make_jpeg(color),
            keep_proportion=False,
        )
    doc.save(path)
    doc.close()
    return path


def pump(root: tk.Tk, until=None, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        root.update()
        if until is not None and until():
            break
        time.sleep(0.015)
    # 再泵几次，确保 after 队列中的收尾回调执行完
    for _ in range(15):
        root.update()
        time.sleep(0.01)


@pytest.fixture
def ui():
    try:
        root, dnd_enabled = app.create_root()
    except Exception as exc:  # 无图形环境
        pytest.skip(f"Tk 不可用：{exc}")
    root.withdraw()
    try:
        controller = app.ComicExtractorApp(root, dnd_enabled)
    except Exception as exc:
        root.destroy()
        pytest.skip(f"GUI 初始化失败：{exc}")
    yield controller
    try:
        controller._alive = False
        root.destroy()
    except Exception:
        pass


def test_drop_parsing_and_batch_extract(ui, tmp_path: Path):
    root = ui.root
    p1 = make_pdf(tmp_path / "第2卷.pdf", pages=3, colors=[(220, 30, 40), (30, 200, 60), (30, 60, 220)])
    p2 = make_pdf(tmp_path / "第10卷.pdf", pages=2)

    class DropEvent:
        data = "{" + str(p1) + "} " + str(p2) + " {" + str(p1) + "}"

    result = ui._on_drop(DropEvent())
    assert result == app.COPY
    assert len(ui.order) == 2
    names = [ui.tree.set(iid, "file") for iid in ui.order]
    assert names == ["第2卷.pdf", "第10卷.pdf"]  # 自然排序：2 在 10 前
    assert ui.empty_hint.winfo_manager() == ""  # 空提示已隐藏

    ui._start_extraction()
    assert ui.running is True
    pump(root, until=lambda: not ui.running)

    assert [ui.tree.set(iid, "status") for iid in ui.order] == ["完成", "完成"]
    assert [ui.tree.set(iid, "count") for iid in ui.order] == ["3", "2"]
    assert ui.progress_var.get() == pytest.approx(100.0)
    assert "提取完成：2 个 PDF，共 5 张图片" in ui.status_var.get()
    assert "3 张" not in ui.status_var.get()

    out1 = tmp_path / "第2卷_images"
    assert (out1 / "0001.jpg").exists() and (out1 / "0003.jpg").exists()
    assert ui.last_output_dir is not None and ui.last_output_dir.exists()
    # 没有待提取项时按钮禁用，再次点击不会重复提取
    assert str(ui.start_btn.cget("state")) == "disabled"
    ui._start_extraction()
    assert len(list(tmp_path.glob("*_images*"))) == 2

    # 追加一个新文件后，只提取新增项，不重复处理已完成项
    p3 = make_pdf(tmp_path / "第11卷.pdf", pages=1)
    ui._add_paths([str(p3)])
    assert "待提取 1" in ui.count_var.get()
    assert str(ui.start_btn.cget("state")) == "normal"
    ui._start_extraction()
    pump(root, until=lambda: not ui.running)
    assert "提取完成：1 个 PDF，共 1 张图片" in ui.status_var.get()
    assert not (tmp_path / "第2卷_images_2").exists()
    assert (tmp_path / "第11卷_images" / "0001.jpg").exists()


def test_drop_formats_keep_windows_backslashes(ui, tmp_path: Path):
    p1 = make_pdf(tmp_path / "第 2 卷.pdf", pages=1)  # 路径含空格
    p2 = make_pdf(tmp_path / "第10卷.pdf", pages=1)

    class DropEvent:
        def __init__(self, data: str):
            self.data = data

    variants = [
        " ".join("{" + str(p) + "}" for p in (p1, p2)),  # Tcl 花括号列表
        "{" + str(p1) + "} " + str(p2).replace("\\", "\\\\"),  # Tcl 转义反斜杠
        str(p1) + "\n" + str(p2),  # 原始换行分隔
    ]
    for data in variants:
        ui._clear_list()
        assert ui._on_drop(DropEvent(data)) == app.COPY
        found = [ui.items[iid].path for iid in ui.order]
        assert {p.name for p in found} == {"第 2 卷.pdf", "第10卷.pdf"}, data
        assert all(p.exists() and p.is_absolute() for p in found)


def test_custom_output_folder_and_error_row(ui, tmp_path: Path):
    root = ui.root
    good = make_pdf(tmp_path / "good.pdf", pages=2)
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"not a pdf at all")

    ui._add_paths([str(good), str(bad)])
    out_root = tmp_path / "统一输出"
    ui.output_mode.set("custom")
    ui.custom_dir.set(str(out_root))
    ui._on_output_mode_change()
    assert str(ui.custom_entry.cget("state")) == "normal"

    ui._start_extraction()
    pump(root, until=lambda: not ui.running)

    statuses = {ui.tree.set(iid, "file"): ui.tree.set(iid, "status") for iid in ui.order}
    assert statuses == {"good.pdf": "完成", "broken.pdf": "失败"}
    assert (out_root / "good_images" / "0001.jpg").exists()
    assert "失败 1 个" in ui.status_var.get()
    bad_item = next(item for item in ui.items.values() if item.path.name == "broken.pdf")
    assert bad_item.error and ("无法打开" in bad_item.error or "损坏" in bad_item.error)
    # 失败项仍属于待提取，可重试
    assert str(ui.start_btn.cget("state")) == "normal"

    # 删除失败项
    bad_iid = bad_item.iid
    ui.tree.selection_set(bad_iid)
    root.update()
    ui._remove_selected()
    assert bad_iid not in ui.items
    assert len(ui.order) == 1
    assert ui.tree.set(ui.order[0], "#") == "1"


def test_clear_list_resets_ui(ui, tmp_path: Path):
    pdf = make_pdf(tmp_path / "a.pdf", pages=1)
    ui._add_paths([str(pdf)])
    ui._clear_list()
    assert ui.order == []
    assert ui.items == {}
    assert ui.empty_hint.winfo_manager() == "place"
    assert "0 个 PDF" in ui.count_var.get()
    assert str(ui.start_btn.cget("state")) == "disabled"
