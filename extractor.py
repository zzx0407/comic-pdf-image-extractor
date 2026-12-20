# Copyright (C) 2026 zzx0407
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

"""漫画 PDF 图片提取核心。

提取策略（按页序）：
1. 优先直接读取 PDF 页面绘制的图片对象；常见漫画 PDF 的 RGB/灰度 JPEG
   直接写出 PDF 内原始 JPEG 字节，不重新编码、不降低画质。
2. 非 JPEG 图片、带透明蒙版（SMask）或 CMYK/特殊色彩空间的图片解码为无损 PNG。
3. 页面没有可提取的图片对象（例如矢量页、纯文字页）时，按 300 DPI 整页渲染为 PNG。
4. 输出文件按页序命名为 0001.jpg / 0002.png ...，不足四位补零。
"""

from __future__ import annotations

import math
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

try:  # PyMuPDF >= 1.24 推荐的新导入名
    import pymupdf as fitz
except ImportError:  # pragma: no cover - 兼容旧版 PyMuPDF
    import fitz  # type: ignore[no-redef]

ProgressCallback = Callable[[int, int, int], None]

DEFAULT_RENDER_DPI = 300
MAX_RENDER_SIDE = 8000
MAX_RENDER_PIXELS = 30_000_000
OUTPUT_FOLDER_SUFFIX = "_images"
MAX_WARNINGS_KEPT = 20

_FILTER_ALIASES = {
    "AHx": "ASCIIHexDecode",
    "A85": "ASCII85Decode",
    "LZW": "LZWDecode",
    "Fl": "FlateDecode",
    "RL": "RunLengthDecode",
    "CCF": "CCITTFaxDecode",
    "DCT": "DCTDecode",
    "JPX": "JPXDecode",
}
_NAME_RE = re.compile(r"/([A-Za-z0-9_.+\-]+)")
_NUMBER_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")
_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class PdfExtractionError(Exception):
    """单个 PDF 无法处理时抛出的可读错误。"""


@dataclass
class ExtractedFile:
    index: int
    name: str
    path: Path
    page: int
    source: str  # "embedded"（直接提取）或 "rendered"（整页渲染兜底）
    width: int
    height: int


@dataclass
class ExtractResult:
    pdf_path: Path
    output_dir: Path | None
    page_count: int = 0
    image_count: int = 0
    embedded_count: int = 0
    rendered_pages: int = 0
    files: list[ExtractedFile] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    warning_count: int = 0
    cancelled: bool = False

    @property
    def status(self) -> str:
        if self.cancelled:
            return "cancelled"
        if self.image_count == 0:
            return "empty"
        return "done"


# ---------------------------------------------------------------------------
# 文件发现与通用工具
# ---------------------------------------------------------------------------


def natural_sort_key(value: str) -> tuple:
    """自然排序：第2卷 < 第10卷，2.pdf < 10.pdf。"""
    parts = re.split(r"(\d+)", value.casefold())
    key: list[tuple[int, object]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return tuple(key)


def expand_pdf_paths(paths: Iterable[str | os.PathLike[str]]) -> list[Path]:
    """展开拖入的文件/文件夹，收集全部 PDF 并按自然顺序去重排序。"""
    found: dict[str, Path] = {}

    def add(candidate: Path) -> None:
        try:
            resolved = candidate.resolve()
        except OSError:
            return
        dedupe_key = os.path.normcase(str(resolved))
        if dedupe_key not in found:
            found[dedupe_key] = resolved

    for raw in paths:
        if raw is None:
            continue
        text = str(raw).strip().strip('"')
        if not text:
            continue
        path = Path(text).expanduser()
        try:
            if path.is_file():
                if path.suffix.lower() == ".pdf":
                    add(path)
            elif path.is_dir():
                for root, dirs, files in os.walk(path, onerror=lambda _e: None):
                    dirs.sort(key=natural_sort_key)
                    for filename in sorted(files, key=natural_sort_key):
                        if filename.lower().endswith(".pdf"):
                            add(Path(root) / filename)
        except OSError:
            continue

    return sorted(found.values(), key=lambda item: natural_sort_key(str(item)))


def _safe_stem(stem: str) -> str:
    cleaned = _INVALID_FILENAME_RE.sub("_", stem).strip().rstrip(". ")
    if not cleaned:
        cleaned = "PDF"
    # 避免超长路径（Windows 传统 260 字符限制）
    return cleaned[:80].rstrip(". ") or "PDF"


def _create_unique_output_dir(parent: Path, stem: str) -> Path:
    """原子地创建一个不会覆盖旧结果的输出文件夹。"""
    base = f"{_safe_stem(stem)}{OUTPUT_FOLDER_SUFFIX}"
    candidate = parent / base
    counter = 2
    while True:
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            return candidate
        except FileExistsError:
            candidate = parent / f"{base}_{counter}"
            counter += 1
            if counter > 10000:  # 极端情况兜底
                candidate = parent / f"{base}_{os.getpid()}"
                candidate.mkdir(parents=False, exist_ok=False)
                return candidate


# ---------------------------------------------------------------------------
# PDF 图片对象读取
# ---------------------------------------------------------------------------


def _xref_key(doc: "fitz.Document", xref: int, key: str) -> tuple[str, str]:
    try:
        value = doc.xref_get_key(xref, key)
        if isinstance(value, (tuple, list)) and len(value) >= 2:
            return str(value[0]), str(value[1])
    except Exception:
        pass
    return "null", "null"


def _filters_of(doc: "fitz.Document", xref: int) -> list[str]:
    key_type, value = _xref_key(doc, xref, "Filter")
    if key_type == "null" or not value:
        return []
    names = _NAME_RE.findall(value)
    return [_FILTER_ALIASES.get(name, name) for name in names]


def _decode_is_default(doc: "fitz.Document", xref: int, components: int) -> bool:
    key_type, value = _xref_key(doc, xref, "Decode")
    if key_type == "null" or not value:
        return True
    nums = [float(num) for num in _NUMBER_RE.findall(value)]
    if not nums:
        return True
    expected = [float(i % 2) for i in range(2 * max(components, 1))]
    return len(nums) == len(expected) and all(
        abs(actual - wanted) < 1e-6 for actual, wanted in zip(nums, expected)
    )


def _jpeg_looks_standalone(data: bytes) -> bool:
    """检查是否为带 SOI 与 EOI 标记的完整 JPEG 流。"""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return False
    return data.rfind(b"\xff\xd9") >= 2


def _can_use_embedded_jpeg(
    doc: "fitz.Document", xref: int, meta: dict
) -> bool:
    """判断能否直接把 PDF 里的 JPEG 原始字节原封不动写出来。"""
    if meta.get("ext", "").lower() not in ("jpeg", "jpg"):
        return False
    components = int(meta.get("colorspace") or 0)
    if components not in (1, 3):
        # CMYK / 特殊多通道色彩空间：外部看图软件可能与 PDF 显示不一致，
        # 统一解码为 RGB PNG，避免二次 JPEG 压缩且保证颜色正确。
        return False
    cs_name = str(meta.get("cs-name") or "").casefold()
    if any(token in cs_name for token in ("cmyk", "lab", "separation", "devicen", "indexed")):
        return False
    if _filters_of(doc, xref) != ["DCTDecode"]:
        return False
    if not _decode_is_default(doc, xref, components):
        return False
    return True


def _is_gray_cs(name: str) -> bool:
    upper = name.upper()
    return "GRAY" in upper and "CMYK" not in upper


def _is_rgb_cs(name: str) -> bool:
    upper = name.upper()
    return "RGB" in upper and "CMYK" not in upper and "LAB" not in upper


def _to_display_pixmap(pix: "fitz.Pixmap") -> "fitz.Pixmap":
    """转换为适合写入 PNG 的灰度或 RGB Pixmap。"""
    if pix.colorspace is None:
        raise ValueError("图片缺少色彩空间信息")
    cs_name = str(pix.colorspace.name or "")
    alpha = bool(pix.alpha)
    base_n = pix.n - (1 if alpha else 0)

    if base_n == 1 and _is_gray_cs(cs_name):
        return pix
    if base_n == 3 and _is_rgb_cs(cs_name):
        return pix

    # CMYK、Lab、Separation、带 alpha 的多通道等统一转 RGB
    if alpha:
        pix = fitz.Pixmap(pix, 0)
    return fitz.Pixmap(fitz.csRGB, pix)


def _normalize_mask(mask: "fitz.Pixmap") -> "fitz.Pixmap":
    if mask.alpha:
        mask = fitz.Pixmap(mask, 0)
    cs_name = str(mask.colorspace.name) if mask.colorspace is not None else ""
    if mask.n == 1 and _is_gray_cs(cs_name):
        return mask
    return fitz.Pixmap(fitz.csGRAY, mask)


def _pixmap_to_png(doc: "fitz.Document", xref: int) -> tuple[bytes, int, int]:
    """用 PDF 页面级解码（含 Decode 数组、色彩空间转换）输出无损 PNG。"""
    pix = fitz.Pixmap(doc, xref)
    pix = _to_display_pixmap(pix)
    return pix.tobytes("png"), pix.width, pix.height


def _compose_alpha_png(
    doc: "fitz.Document", xref: int, smask: int, meta: dict
) -> tuple[bytes, int, int]:
    """把图片与软蒙版（SMask）合成为带透明通道的无损 PNG。"""
    # 首选官方推荐路线：extract_image + mask
    try:
        base = fitz.Pixmap(meta["image"])
        if base.alpha:
            # 某些内嵌格式（如 JPX）可能已自带透明通道
            base = _to_display_pixmap(base)
            return base.tobytes("png"), base.width, base.height
        base = _to_display_pixmap(base)

        mask_meta = doc.extract_image(smask)
        if not mask_meta or not mask_meta.get("image"):
            return base.tobytes("png"), base.width, base.height
        mask = _normalize_mask(fitz.Pixmap(mask_meta["image"]))
        if (mask.width, mask.height) != (base.width, base.height):
            # 尺寸不一致时不强行套蒙版，宁可保留完整底色也不丢图
            return base.tobytes("png"), base.width, base.height
        combined = fitz.Pixmap(base, mask)
        return combined.tobytes("png"), combined.width, combined.height
    except Exception:
        # 再试直接按 xref 解码
        base = fitz.Pixmap(doc, xref)
        base = _to_display_pixmap(base)
        if base.alpha:
            return base.tobytes("png"), base.width, base.height
        mask = _normalize_mask(fitz.Pixmap(doc, smask))
        if (mask.width, mask.height) != (base.width, base.height):
            return base.tobytes("png"), base.width, base.height
        combined = fitz.Pixmap(base, mask)
        return combined.tobytes("png"), combined.width, combined.height


def _extract_xref_image(
    doc: "fitz.Document", xref: int
) -> tuple[bytes, str, int, int] | None:
    """提取单个图片 XObject，返回 (数据, 扩展名, 宽, 高)。"""
    if xref <= 0:
        return None
    key_type, image_mask = _xref_key(doc, xref, "ImageMask")
    if key_type != "null" and image_mask.strip().lower() == "true":
        return None

    meta = doc.extract_image(xref)
    if not meta or not meta.get("image"):
        raise ValueError(f"xref {xref} 不是可读取的图片对象")

    smask = int(meta.get("smask") or 0)
    if smask <= 0:
        sm_type, sm_value = _xref_key(doc, xref, "SMask")
        if sm_type == "xref":
            match = re.search(r"\d+", sm_value)
            if match:
                smask = int(match.group(0))

    if smask > 0:
        data, width, height = _compose_alpha_png(doc, xref, smask, meta)
        return data, "png", width, height

    # 1) 原始 JPEG 直出：字节级无损
    if _can_use_embedded_jpeg(doc, xref, meta):
        try:
            raw = doc.xref_stream_raw(xref)
        except Exception:
            raw = meta.get("image", b"")
        if _jpeg_looks_standalone(raw):
            return raw, "jpg", int(meta.get("width") or 0), int(meta.get("height") or 0)

    # 2) PyMuPDF 已解码为 PNG 的常规图片（Flate、JPX、CCITT、JBIG2 等）
    ext = str(meta.get("ext") or "").lower()
    components = int(meta.get("colorspace") or 0)
    if ext == "png" and components in (1, 3):
        data = meta["image"]
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return data, "png", int(meta.get("width") or 0), int(meta.get("height") or 0)

    # 3) CMYK JPEG、特殊 Decode 数组、特殊色彩空间、其他格式：页面级解码为无损 PNG
    try:
        data, width, height = _pixmap_to_png(doc, xref)
        return data, "png", width, height
    except Exception:
        # 最后兜底：若本身是完整 JPEG，至少输出原始 JPEG
        if ext in ("jpeg", "jpg") and _jpeg_looks_standalone(meta["image"]):
            return (
                meta["image"],
                "jpg",
                int(meta.get("width") or 0),
                int(meta.get("height") or 0),
            )
        raise


def _page_image_entries(page: "fitz.Page") -> list[tuple[int, int, int]]:
    """按页面绘制顺序返回去重后的 (xref, 宽, 高)。"""
    entries: list[tuple[int, int, int]] = []
    seen: set[int] = set()

    try:
        infos = page.get_image_info(xrefs=True)
    except Exception:
        infos = []

    for info in infos:
        try:
            xref = int(info.get("xref") or 0)
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
        except (TypeError, ValueError):
            continue
        if xref <= 0 or width < 2 or height < 2 or xref in seen:
            continue
        seen.add(xref)
        entries.append((xref, width, height))

    # 兼容极少数 get_image_info 不返回 xref 的情况
    if not entries:
        try:
            for item in page.get_images(full=True):
                xref = int(item[0])
                width = int(item[2])
                height = int(item[3])
                if xref <= 0 or width < 2 or height < 2 or xref in seen:
                    continue
                seen.add(xref)
                entries.append((xref, width, height))
        except Exception:
            pass

    return entries


def _render_page_png(
    page: "fitz.Page", dpi: int = DEFAULT_RENDER_DPI
) -> tuple[bytes, int, int]:
    rect = page.rect
    if rect.width <= 0 or rect.height <= 0:
        raise ValueError("页面尺寸无效")
    zoom = max(float(dpi), 72.0) / 72.0
    long_side = max(rect.width, rect.height) * zoom
    if long_side > MAX_RENDER_SIDE:
        zoom *= MAX_RENDER_SIDE / long_side
    pixels = rect.width * rect.height * zoom * zoom
    if pixels > MAX_RENDER_PIXELS:
        zoom *= math.sqrt(MAX_RENDER_PIXELS / pixels)
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False, annots=True)
    return pix.tobytes("png"), pix.width, pix.height


# ---------------------------------------------------------------------------
# 对外主函数
# ---------------------------------------------------------------------------


def _add_warning(result: ExtractResult, message: str) -> None:
    result.warning_count += 1
    if len(result.warnings) < MAX_WARNINGS_KEPT:
        result.warnings.append(message)


def _describe_open_error(pdf_path: Path, exc: Exception) -> str:
    if not pdf_path.exists():
        return "文件不存在"
    text = str(exc)
    lowered = text.casefold()
    if "cannot open" in lowered or "broken" in lowered or "format" in lowered:
        return "无法打开 PDF（文件可能已损坏或不是有效的 PDF）"
    if "permission" in lowered or "access" in lowered:
        return "无法读取文件（可能被占用或没有权限）"
    return f"无法打开 PDF：{text or type(exc).__name__}"


def extract_pdf(
    pdf_path: str | os.PathLike[str],
    output_root: str | os.PathLike[str] | None = None,
    *,
    render_dpi: int = DEFAULT_RENDER_DPI,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> ExtractResult:
    """提取一个 PDF 中的全部漫画图片。

    Args:
        pdf_path: 输入 PDF 路径。
        output_root: 输出根目录；None 表示放在 PDF 所在目录。
        render_dpi: 无图片页整页渲染时使用的 DPI。
        progress: 回调 ``(已处理页数, 总页数, 已输出图片数)``。
        cancel_event: 置位后会在当前页处理完后安全停止，保留已完成的结果。

    Returns:
        ExtractResult；取消时 ``cancelled`` 为 True。
    """
    source_path = Path(pdf_path).expanduser()
    try:
        source_path = source_path.resolve()
    except OSError:
        pass

    if cancel_event is not None and cancel_event.is_set():
        return ExtractResult(pdf_path=source_path, output_dir=None, cancelled=True)

    try:
        doc = fitz.open(source_path)
    except Exception as exc:
        raise PdfExtractionError(_describe_open_error(source_path, exc)) from exc

    result = ExtractResult(pdf_path=source_path, output_dir=None)
    index = 0
    try:
        if getattr(doc, "needs_pass", False):
            if not doc.authenticate(""):
                raise PdfExtractionError("PDF 已加密，需要密码")
        if not getattr(doc, "is_pdf", True):
            raise PdfExtractionError("不是有效的 PDF 文件")

        page_count = int(doc.page_count)
        if page_count <= 0:
            raise PdfExtractionError("PDF 没有页面")
        result.page_count = page_count

        parent = (
            Path(output_root).expanduser().resolve()
            if output_root is not None
            else source_path.parent
        )
        try:
            parent.mkdir(parents=True, exist_ok=True)
            output_dir = _create_unique_output_dir(parent, source_path.stem)
        except OSError as exc:
            raise PdfExtractionError(f"无法创建输出文件夹：{exc}") from exc
        result.output_dir = output_dir

        for page_index in range(page_count):
            if cancel_event is not None and cancel_event.is_set():
                result.cancelled = True
                break

            page_no = page_index + 1
            try:
                page = doc.load_page(page_index)
            except Exception:
                _add_warning(result, f"第 {page_no} 页：读取页面失败")
                if progress is not None:
                    progress(page_no, page_count, index)
                continue

            entries = _page_image_entries(page)
            extracted_on_page = 0

            for xref, _meta_w, _meta_h in entries:
                if cancel_event is not None and cancel_event.is_set():
                    result.cancelled = True
                    break
                try:
                    extracted = _extract_xref_image(doc, xref)
                except Exception:
                    _add_warning(
                        result,
                        f"第 {page_no} 页：有内嵌图片读取失败，已尝试跳过或整页渲染",
                    )
                    continue
                if extracted is None:
                    continue
                data, ext, width, height = extracted
                index += 1
                filename = f"{index:04d}.{ext}"
                destination = output_dir / filename
                try:
                    destination.write_bytes(data)
                except OSError as exc:
                    raise PdfExtractionError(
                        f"写入图片失败（磁盘空间不足或没有写入权限）：{exc}"
                    ) from exc
                result.files.append(
                    ExtractedFile(
                        index=index,
                        name=filename,
                        path=destination,
                        page=page_no,
                        source="embedded",
                        width=int(width),
                        height=int(height),
                    )
                )
                result.embedded_count += 1
                extracted_on_page += 1

            if result.cancelled:
                break

            # 没有任何可提取图片对象的页面：整页渲染为无损 PNG
            if extracted_on_page == 0:
                try:
                    data, width, height = _render_page_png(page, dpi=render_dpi)
                except Exception:
                    _add_warning(
                        result,
                        f"第 {page_no} 页：没有可提取的图片，整页渲染也失败",
                    )
                else:
                    index += 1
                    filename = f"{index:04d}.png"
                    destination = output_dir / filename
                    try:
                        destination.write_bytes(data)
                    except OSError as exc:
                        raise PdfExtractionError(
                            f"写入图片失败（磁盘空间不足或没有写入权限）：{exc}"
                        ) from exc
                    result.files.append(
                        ExtractedFile(
                            index=index,
                            name=filename,
                            path=destination,
                            page=page_no,
                            source="rendered",
                            width=int(width),
                            height=int(height),
                        )
                    )
                    result.rendered_pages += 1

            result.image_count = index
            if progress is not None:
                try:
                    progress(page_no, page_count, index)
                except Exception:
                    pass

        result.image_count = index
    finally:
        try:
            doc.close()
        except Exception:
            pass

    # 失败/取消且一张图都没有时，不留下空文件夹
    if index == 0 and not result.cancelled:
        if result.output_dir is not None:
            try:
                result.output_dir.rmdir()
            except OSError:
                pass
            result.output_dir = None
        detail = f"（{result.warnings[-1]}）" if result.warnings else ""
        raise PdfExtractionError(f"未能从 PDF 中提取任何图片{detail}")

    if result.cancelled and index == 0 and result.output_dir is not None:
        try:
            result.output_dir.rmdir()
        except OSError:
            pass
        result.output_dir = None

    return result


def extract_many(
    pdf_paths: Iterable[str | os.PathLike[str]],
    output_root: str | os.PathLike[str] | None = None,
    *,
    render_dpi: int = DEFAULT_RENDER_DPI,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[ExtractResult]:
    """顺序批量提取（供命令行自检/测试使用；单个失败不会中断其余文件）。"""
    results: list[ExtractResult] = []
    for pdf in pdf_paths:
        try:
            results.append(
                extract_pdf(
                    pdf,
                    output_root,
                    render_dpi=render_dpi,
                    progress=progress,
                    cancel_event=cancel_event,
                )
            )
        except PdfExtractionError as exc:
            results.append(
                ExtractResult(
                    pdf_path=Path(pdf),
                    output_dir=None,
                    warnings=[str(exc)],
                    warning_count=1,
                )
            )
        if cancel_event is not None and cancel_event.is_set():
            break
    return results
