# Third-party notices

This project's own code is under the MIT License in `LICENSE`. The repo also carries pinned package wheels in `wheels\`, and the release zip carries a portable Python in `runtime\`. Each keeps its own license, and its license text ships with it.

| Work | Where | License | License text |
|---|---|---|---|
| charset-normalizer 3.5.3 | `wheels\`, `runtime\Lib\site-packages` | MIT | `charset_normalizer-3.5.3.dist-info\licenses\LICENSE` |
| Pillow 13.0.0 | `wheels\`, `runtime\Lib\site-packages` | MIT-CMU (its wheel also bundles libjpeg-turbo, libpng, zlib, libtiff, libwebp, FreeType, lcms2, OpenJPEG and others under their own permissive licenses) | `pillow-13.0.0.dist-info\licenses\LICENSE` |
| reportlab 5.1.3 | `wheels\`, `runtime\Lib\site-packages` | BSD-3-Clause | `reportlab-5.1.3.dist-info\licenses\LICENSE` |
| Bitstream Vera fonts (inside reportlab) | `runtime\Lib\site-packages\reportlab\fonts` | Bitstream Vera Fonts License | `reportlab\fonts\bitstream-vera-license.txt` |
| CPython 3.13.18, portable build from python-build-standalone | release zip, `runtime\` | PSF License 2.0; its bundled parts (OpenSSL, SQLite, zlib, bzip2, xz, libffi, Tcl/Tk and others) under their own licenses | `runtime\LICENSE.txt`, `runtime\tcl\tk8.6\license.terms` |
| pip 26.2.2 and the packages it vendors | release zip, `runtime\Lib\site-packages` | MIT (vendored parts: MIT, BSD, Apache-2.0, MPL-2.0) | `pip-26.2.2.dist-info\licenses\` |

Anyone who passes on a copy must keep these license files with it.
