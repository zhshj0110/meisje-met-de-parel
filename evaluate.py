#!/usr/bin/env python3
"""Render the SVG with headless Chrome (GPU and software raster) and score it against the reference.

usage: python3 evaluate.py REFERENCE.jpg [SVG]      (needs numpy + opencv-python)

Chrome is looked up at the macOS default location; set CHROME=/path/to/chrome to override.
"""
import os, subprocess, sys, tempfile
import cv2, numpy as np

CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
ref_path = sys.argv[1]
svg = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else "meisje-met-de-parel.svg")
ref = cv2.imread(ref_path).astype(np.float64)
H, W = ref.shape[:2]


def render(out, *flags):
    subprocess.run([CHROME, "--headless=new", "--hide-scrollbars", "--force-device-scale-factor=1",
                    f"--window-size={W},{H}", "--virtual-time-budget=120000", *flags,
                    f"--screenshot={out}", "file://" + svg],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return cv2.imread(out).astype(np.float64)


def ssim(a, b):
    a, b = (cv2.cvtColor(x.astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float64) for x in (a, b))
    g = lambda x: cv2.GaussianBlur(x, (11, 11), 1.5)
    ma, mb = g(a), g(b)
    va, vb, c = g(a * a) - ma * ma, g(b * b) - mb * mb, g(a * b) - ma * mb
    return (((2 * ma * mb + 6.5025) * (2 * c + 58.5225)) / ((ma * ma + mb * mb + 6.5025) * (va + vb + 58.5225))).mean()


with tempfile.TemporaryDirectory() as tmp:
    for name, flags in (("gpu raster", ()), ("software raster", ("--disable-gpu",))):
        d = render(os.path.join(tmp, "r.png"), *flags) - ref
        x = d + ref
        print(f"{name:16s} PSNR {10 * np.log10(255 ** 2 / (d ** 2).mean()):.2f} dB  SSIM {ssim(x, ref):.4f}  "
              f"MAE {abs(d).mean():.2f}  bias {d.mean():+.2f}")
