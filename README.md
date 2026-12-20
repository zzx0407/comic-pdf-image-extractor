# 漫画 PDF 图片提取器

Windows 10 桌面小工具：把漫画 PDF 里内嵌的图片按页序提取出来，尽量保持原图无损，并把输出文件按 `0001.jpg`、`0002.png`… 连续编号。

界面基于 Tkinter，拖拽基于 tkinterdnd2（Windows 原生 OLE 拖放），PDF 解析基于 PyMuPDF。所有处理都在本机完成，文件不上传。

![界面预览](assets/interface-preview.svg)

## 功能

- **批量拖拽**：可以把多个 PDF、整个文件夹直接拖进窗口；拖入文件夹会递归找出里面所有 PDF，自动去重并按自然顺序排列（`第2卷` 排在 `第10卷` 前面）。
- **无损优先**：
  - RGB / 灰度 JPEG 直接写出 PDF 里的原始 JPEG 字节，不重新编码、不降画质（与 PDF 内的 JPEG 流逐字节一致）。
  - 带透明蒙版（SMask）的图片合成透明 PNG；Flate、JPEG 2000、CCITT 传真等非 JPEG 图片解码为无损 PNG；CMYK JPEG 转为无损 RGB PNG，颜色与 PDF 渲染一致。
  - 页面里没有可提取的图片对象（纯矢量、文字或空白页）时，按 300 DPI 整页渲染为 PNG 兜底（最大边 8000 像素、最多 3000 万像素）。
- **编号清晰**：每个 PDF 输出到独立文件夹 `<PDF 文件名>_images`，默认在 PDF 所在目录；文件按页序命名为 `0001.jpg`、`0002.png`…，四位补零，扩展名保留实际格式。
- **不覆盖旧结果**：目标文件夹已存在时自动改用 `_images_2`、`_images_3`…。
- **简洁界面**：文件队列表格显示状态、图片数量和输出文件夹；支持重复提取失败/取消的项、双击完成行打开输出文件夹、随时取消；可选“PDF 所在文件夹”或“统一输出到”指定目录。

## 直接使用

发布包里的 `ComicPDFImageExtractor.exe` 解压后即可运行，支持 64 位 Windows 10（Windows 11 同样可用），不需要安装 Python。源码仓库不提交预编译二进制，需要时可按下方步骤从源码重新打包。

1. 把 PDF 或文件夹拖到窗口上方拖拽区，或点“选择 PDF 文件” / “选择文件夹”。
2. 需要的话切换底部“输出位置”。
3. 点“开始提取”，等状态变为“完成”。双击完成的行可以打开对应输出文件夹。

> 这个 exe 没有做代码签名，首次运行时 Windows SmartScreen 可能提示“已保护你的电脑”，点“更多信息 → 仍要运行”即可。单文件版启动时会先解压到临时目录，第一次打开会稍慢。

## 提取规则与限制

- 直接提取的是 PDF 内嵌的图片原始数据：页面旋转、裁切、拼版等排版效果不会烘焙进图片；同一页有多张图时按页面绘制顺序输出，同一张图重复绘制只保留一次。
- 加密且需要密码的 PDF 暂不支持，会在对应行标为“失败”并给出原因。
- 这是按页序编号的图片提取工具，不做 OCR，也不把多页合并或重新打包成 PDF/压缩包。
- 输出图片不做额外锐化、降噪或放大。

## 从源码运行

需要 64 位 Python 3.11（官方安装包自带 Tk）：

```powershell
python -m venv .venv
.\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt
.\\.venv\\Scripts\\python.exe app.py
```

运行测试（需要桌面会话，GUI 测试会创建隐藏 Tk 窗口）：

```powershell
.\\.venv\\Scripts\\python.exe -m pip install -r requirements-dev.txt
.\\.venv\\Scripts\\python.exe -m pytest -q
```

重新打包 Windows 单文件 exe：

```powershell
.\\build.ps1
```

产物在 `dist\\ComicPDFImageExtractor.exe`。

## 项目结构

```text
ComicPDFImageExtractor/
├─ app.py                  # Tkinter 界面、拖拽、队列与后台提取线程
├─ extractor.py            # PDF 图片提取核心（PyMuPDF）
├─ assets/
│  └─ interface-preview.svg # 界面预览图（README 展示用）
├─ tools/make_icon.py      # 生成图标的小脚本（Pillow）
├─ tests/
│  ├─ test_extractor.py    # 核心无损/兜底/排序/错误处理测试
│  └─ test_gui_logic.py    # 拖拽解析、批量队列与输出设置测试
├─ build.ps1               # PyInstaller 打包脚本
├─ requirements.txt        # 运行时依赖
├─ requirements-dev.txt    # 测试与打包依赖
├─ LICENSE                 # GNU AGPL-3.0 许可证全文
├─ THIRD_PARTY_NOTICES.md  # 第三方组件与许可声明
└─ README.md
```

应用图标 `assets/icon.ico` 默认不提交到仓库，首次运行 `build.ps1` 或 `tools/make_icon.py` 时会自动生成。

## 实现参考

写这个工具前看了几个 GitHub 开源项目和官方文档，最终采用的方案：

- [twotreeszf/ComicsTools](https://github.com/twotreeszf/ComicsTools)：参考了 `extract_images.py` 按页顺序、四位补零命名的思路；它把所有图片统一转成 JPG（quality=85）会二次压缩，不符合无损要求，因此没有沿用。
- [pymupdf/PyMuPDF-Utilities](https://github.com/pymupdf/PyMuPDF-Utilities)：参考 `examples/extract-images/extract-from-pages.py` 用 `extract_image` 取图、合并 `SMask`、特殊色彩空间转 PNG 的做法；在此基础上增加了原始 JPEG 字节直出、CMYK 无损转 RGB PNG、无图页整页渲染兜底等处理。
- [PyMuPDF 官方文档](https://pymupdf.readthedocs.io/)：图片提取与 `Pixmap` 解码接口。
- [MariyaSha/PDFExtract](https://github.com/MariyaSha/PDFExtract)：了解过 Tkinter 文件选择与拖拽式界面的形态。

以上仅参考公开 API 用法、处理思路与界面形态，未复制上述仓库源码；界面、提取逻辑和打包脚本均为独立实现。

## 许可证

本项目以 **GNU Affero General Public License v3.0（AGPL-3.0）** 发布，全文见 [LICENSE](LICENSE)。第三方组件及其许可文本见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

- [PyMuPDF](https://github.com/pymupdf/PyMuPDF) 采用 AGPL-3.0 / Artifex 商业许可双授权；[tkinterdnd2](https://github.com/Eliav2/tkinterdnd2) 采用 MIT 许可。
- 对外分发打包后的 `ComicPDFImageExtractor.exe` 时，请同时提供对应版本的完整源码、`LICENSE` 和 `THIRD_PARTY_NOTICES.md`，或向 Artifex 获取 PyMuPDF 商业授权。
