"""Capture a single window (PrintWindow), never the whole desktop."""
import ctypes
import sys
from ctypes import wintypes

from PySide6.QtGui import QImage

user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
for fn in (user32.GetWindowDC, gdi32.CreateCompatibleDC, gdi32.CreateCompatibleBitmap, gdi32.SelectObject):
    fn.restype = ctypes.c_void_p


def grab(hwnd: int, out: str) -> None:
    user32.SetProcessDPIAware()
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    wdc = ctypes.c_void_p(user32.GetWindowDC(hwnd))
    mdc = ctypes.c_void_p(gdi32.CreateCompatibleDC(wdc))
    bmp = ctypes.c_void_p(gdi32.CreateCompatibleBitmap(wdc, w, h))
    gdi32.SelectObject(mdc, bmp)
    user32.PrintWindow(wintypes.HWND(hwnd), mdc, 2)
    buf = ctypes.create_string_buffer(w * h * 4)

    class BMI(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("w", wintypes.LONG), ("h", wintypes.LONG), ("planes", wintypes.WORD),
                    ("bpp", wintypes.WORD), ("rest", wintypes.DWORD * 6)]

    bmi = BMI(40, w, -h, 1, 32)
    gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
    QImage(buf.raw, w, h, QImage.Format.Format_RGB32).save(out)


if __name__ == "__main__":
    grab(int(sys.argv[1]), sys.argv[2])
