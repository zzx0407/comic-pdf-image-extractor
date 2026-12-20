# Third-Party Notices

This project is licensed under the GNU Affero General Public License v3.0 or later (see `LICENSE`). The Windows executable also contains or is built with the following third-party components.

## Runtime components bundled in the executable

### PyMuPDF / MuPDF

- Package: `PyMuPDF` 1.26.7 (includes MuPDF)
- Copyright: Artifex Software, Inc. and contributors
- License: dual-licensed under GNU Affero General Public License v3.0 (AGPL-3.0) or the Artifex Commercial License
- Source: <https://github.com/pymupdf/PyMuPDF>
- License text: `LICENSE` in this repository (AGPL-3.0)
- Commercial licensing: <https://artifex.com/licensing/>
- Additional notices for MuPDF and its bundled third-party libraries: see the PyMuPDF source tree and the `PyMuPDF` distribution metadata (`pymupdf-1.26.7.dist-info`).

### tkinterdnd2

- Package: `tkinterdnd2` 0.7.0
- Homepage: <https://github.com/Eliav2/tkinterdnd2>
- License: MIT

```text
MIT License

Copyright (c) 2020 Philippe Gagné

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### TkDND

- Bundled with `tkinterdnd2`
- Copyright: George Petasis and contributors
- Source: <https://github.com/petasis/tkdnd>

### Python, Tcl and Tk

- Python 3.11 runtime — Copyright Python Software Foundation, PSF License Agreement
- Tcl/Tk — Copyright Regents of the University of California, Sun Microsystems, Inc., Scriptics Corporation, and other parties; BSD-style Tcl/Tk license

### PyInstaller

- Build tool: PyInstaller 6.22.3
- License: GPL-2.0-or-later with a special exception allowing built applications to be distributed under other licenses
- Source: <https://github.com/pyinstaller/pyinstaller>

## Development and test dependencies (not bundled in the executable)

- pytest 9.2.0 — MIT
- Pillow 13.0.0 — MIT-CMU
- img2pdf 0.6.3 — LGPL-3.0 (brings pikepdf 10.18.5, MPL-2.0)

## Credits

See the "实现参考" section in `README.md` for the open-source projects consulted for API usage, processing ideas and UI layout. Only public API usage and general ideas were referenced; no source code from those projects was copied.
