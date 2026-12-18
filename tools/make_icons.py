"""Render tstime/icons/tstime.svg to the PNGs and the Windows .ico next to it.

Usage: .venv/bin/python tools/make_icons.py tstime/icons [preview.png]
"""
import sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

folder = Path(sys.argv[1])
app = QGuiApplication([])
r = QSvgRenderer(str(folder / "tstime.svg"))
assert r.isValid()
def render(n):
    img = QImage(n, n, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); r.render(p); p.end()
    return img
for n in (16, 32, 48, 64, 128, 256):
    render(n).save(str(folder / f"tstime-{n}.png"))
print("ico:", render(256).save(str(folder / "tstime.ico"), "ICO"))
# preview sheet
sheet = QImage(256 + 128 + 64 + 32 + 16 + 60, 256, QImage.Format_ARGB32); sheet.fill(Qt.white)
p = QPainter(sheet); x = 0
for n in (256, 128, 64, 32, 16):
    p.drawImage(x, 0, render(n)); x += n + 12
p.end()
if len(sys.argv) > 2:
    sheet.save(sys.argv[2])
