#!/usr/bin/env python3
"""把 meisje-met-de-parel.svg 合成为一段"画笔作画"的视频。

做法：
1. 按 SVG 自带的图层顺序（背景 → 底层各部位 → 罩染 → 笔触 → 裂纹 → 表面 → 色彩罩染）
   把画面拆成若干"步骤"，用 resvg 渲染每一步完成后的累积画面（关键帧，缓存在 work/）。
2. 相邻两个关键帧做差，得到这一步要画的区域；在区域上按一定角度排布来回的笔触路径。
3. 画笔沿路径移动，笔经过的地方才显出新的颜料（带鬃毛纹理和湿边过渡），
   笔在笔触之间抬起、移动。最后用 ffmpeg 编码成 mp4。

用法：
    python paint_video.py                    # 1080 宽，30fps，输出 output/meisje-met-de-parel-painting.mp4
    python paint_video.py --preview          # 540 宽快速预览
    python paint_video.py --speed 1.5        # 整体加速 1.5 倍
"""
from __future__ import annotations

import argparse
import hashlib
import math
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import resvg_py
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ET.register_namespace("dc", "http://purl.org/dc/elements/1.1/")


@dataclass(frozen=True)
class Stage:
    caption: str
    select: str      # "rect:bg" 表示根节点下的背景矩形；"rect:<id>" / "g:<id>" 按 id 查找
    chunks: int      # 这一组按文档顺序拆成几步来画（拆多了中间状态会有零散空洞）
    radius: float    # 笔刷半径（以 1080 宽为基准的像素）
    angle: float     # 笔触方向（度）
    seconds: float   # 每一步的时长


STAGES = [
    Stage("Priming · dark background", "rect:bg", 1, 60, 8, 3.0),
    Stage("Underpainting · background", "g:ground", 1, 30, 20, 4.5),
    Stage("Underpainting · jacket and collar", "g:jacket-and-collar", 1, 20, -35, 6.5),
    Stage("Underpainting · face and neck", "g:face-and-neck", 1, 12, 12, 7.5),
    Stage("Underpainting · turban", "g:turban", 1, 14, 78, 9.0),
    Stage("Tonal glazes", "g:tonal-glazes", 1, 30, 45, 4.0),
    Stage("Brushwork", "g:brushwork", 1, 10, -20, 3.0),
    Stage("Craquelure", "g:craquelure", 1, 40, 0, 2.6),
    Stage("Paint surface · highlights", "rect:surface-light", 1, 40, 30, 2.4),
    Stage("Paint surface · dark creases", "rect:surface-shade", 1, 40, -30, 2.4),
    Stage("Colour glazes", "g:colour-glazes", 1, 36, 60, 4.0),
]

FINAL_TITLE = "Girl with a Pearl Earring"
FINAL_SUBTITLE = "Meisje met de parel"


# --------------------------------------------------------------------------- SVG → 关键帧

def build_units(root: ET.Element) -> list[tuple[int, list[ET.Element]]]:
    """把 SVG 拆成按作画顺序排列的单元：[(stage 下标, [元素...]), ...]"""
    by_id = {e.get("id"): e for e in root.iter() if e.get("id")}
    units = []
    for si, st in enumerate(STAGES):
        kind, name = st.select.split(":", 1)
        if kind == "rect":
            if name == "bg":
                el = next(c for c in root if c.tag == f"{{{SVG_NS}}}rect")
            else:
                el = by_id[name]
            units.append((si, [el]))
        else:
            kids = list(by_id[name])
            n = max(1, min(st.chunks, len(kids)))
            for part in np.array_split(np.arange(len(kids)), n):
                units.append((si, [kids[i] for i in part]))
    return units


_WORKER: dict = {}


def _worker_init(svg_path: str, w: int, h: int) -> None:
    root = ET.parse(svg_path).getroot()
    root.set("width", str(w))
    root.set("height", str(h))
    _WORKER.update(root=root, units=build_units(root), size=(w, h))


def _worker_render(k: int, out: str) -> str:
    """渲染"前 k 个单元已画完"的画面。"""
    root, units = _WORKER["root"], _WORKER["units"]
    w, h = _WORKER["size"]
    if k == 0:
        Image.new("RGBA", (w, h), (0, 0, 0, 0)).save(out)
        return out
    for i, (_, els) in enumerate(units):
        for e in els:
            if i >= k:
                e.set("display", "none")
            elif "display" in e.attrib:
                del e.attrib["display"]
    png = bytes(resvg_py.svg_to_bytes(svg_string=ET.tostring(root, encoding="unicode")))
    tmp = out + ".tmp"
    with open(tmp, "wb") as f:
        f.write(png)
    os.replace(tmp, out)
    return out


def render_keyframes(svg: Path, w: int, h: int, jobs: int) -> tuple[list[Path], list[int]]:
    root = ET.parse(svg).getroot()
    units = build_units(root)
    unit_stage = [si for si, _ in units]
    del root
    sig = hashlib.sha1(
        (repr([(st.select, st.chunks) for st in STAGES]) + str(svg.stat().st_size) + str(int(svg.stat().st_mtime))).encode()
    ).hexdigest()[:10]
    cache = HERE / "work" / f"keyframes_{w}x{h}_{sig}"
    cache.mkdir(parents=True, exist_ok=True)
    paths = [cache / f"kf_{k:03d}.png" for k in range(len(units) + 1)]
    todo = [k for k, p in enumerate(paths) if not p.exists()]
    if todo:
        print(f"渲染 {len(todo)} 张关键帧（{w}x{h}，{jobs} 进程）…", flush=True)
        t0 = time.time()
        # 越往后的关键帧内容越多、越慢，先派发
        todo.sort(reverse=True)
        with ProcessPoolExecutor(jobs, initializer=_worker_init, initargs=(str(svg), w, h)) as ex:
            futs = [ex.submit(_worker_render, k, str(paths[k])) for k in todo]
            for i, f in enumerate(futs, 1):
                f.result()
                print(f"  关键帧 {i}/{len(todo)}  ({time.time() - t0:.0f}s)", flush=True)
    else:
        print(f"使用缓存的关键帧：{cache}")
    return paths, unit_stage


# --------------------------------------------------------------------------- 画布与笔触规划

def canvas_texture(w: int, h: int, s: float) -> np.ndarray:
    """打过底的亚麻画布。"""
    rng = np.random.default_rng(7)
    base = np.array([212, 198, 170], np.float32)
    fine = rng.normal(0, 1, (h, w)).astype(np.float32)
    period = max(3.0, 5.0 * s)
    weave = (np.sin(np.arange(w) * 2 * np.pi / period)[None, :]
             * np.sin(np.arange(h) * 2 * np.pi / period)[:, None]).astype(np.float32)
    low = cv2.GaussianBlur(rng.normal(0, 1, (h, w)).astype(np.float32), (0, 0), 40 * s)
    low /= low.std() + 1e-6
    tex = base[None, None, :] + (5 * fine + 6 * weave + 7 * low)[..., None]
    return np.clip(tex, 0, 255).astype(np.float32)


def load_keyframe(path: Path, canvas: np.ndarray) -> np.ndarray:
    im = np.asarray(Image.open(path).convert("RGBA"), np.float32)
    a = im[..., 3:4] / 255.0
    return im[..., :3] * a + canvas * (1 - a)


def change_mask(a: np.ndarray, b: np.ndarray, r: float) -> np.ndarray:
    d = np.abs(b - a).max(axis=2)
    d = cv2.GaussianBlur(d, (0, 0), 2)
    m = (d > 5).astype(np.uint8)
    k = max(3, int(r * 0.6) | 1)
    return cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))) > 0


def plan_strokes(mask: np.ndarray, r: float, angle: float, rng) -> list[np.ndarray]:
    """在 mask 上按 angle 方向排布来回的笔触（boustrophedon）。"""
    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return []
    th = math.radians(angle)
    d = np.array([math.cos(th), math.sin(th)])
    n = np.array([-d[1], d[0]])
    u = xs * d[0] + ys * d[1]
    v = xs * n[0] + ys * n[1]
    du = max(2.0, r * 0.5)
    us = np.arange(u.min() - r, u.max() + r, du)
    strokes = []
    row = 0
    for v0 in np.arange(v.min(), v.max() + 1, r * 1.35):
        phase = rng.uniform(0, 2 * np.pi)
        vv = v0 + r * 0.22 * np.sin(us / (4.5 * r) + phase)
        P = us[:, None] * d[None, :] + vv[:, None] * n[None, :]
        xi, yi = np.round(P[:, 0]).astype(int), np.round(P[:, 1]).astype(int)
        inside = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
        on = np.zeros(len(us), bool)
        on[inside] = mask[yi[inside], xi[inside]]
        # 填补短间隙，避免笔触碎成小点
        idx = np.flatnonzero(on)
        if len(idx) == 0:
            continue
        gaps = np.flatnonzero(np.diff(idx) > 1)
        for g in gaps:
            if idx[g + 1] - idx[g] <= 4:
                on[idx[g]:idx[g + 1]] = True
        runs, start = [], None
        for i, flag in enumerate(np.append(on, False)):
            if flag and start is None:
                start = i
            elif not flag and start is not None:
                runs.append((start, i))
                start = None
        row_strokes = []
        for a, b in runs:
            seg = P[a:b]
            if len(seg) == 1:
                seg = np.vstack([seg - d * r * 0.4, seg + d * r * 0.4])
            seg = np.clip(seg, [-r, -r], [w + r, h + r])
            row_strokes.append(seg)
        if row % 2:
            row_strokes = [s[::-1] for s in row_strokes[::-1]]
        strokes.extend(row_strokes)
        row += 1
    return strokes


@dataclass
class Plan:
    pts: np.ndarray      # (N,2) 画笔途经点
    times: np.ndarray    # (N,) 到达每个点的时间
    painting: np.ndarray  # (N-1,) 每段是否在落笔作画
    reveal: np.ndarray   # (h,w) 每个像素被笔扫到的时间
    fade: np.ndarray     # (h,w) 颜料显现所需的时长


def plan_chunk(a, b, r, angle, duration, start_pos, rng) -> Plan:
    h, w = a.shape[:2]
    mask = change_mask(a, b, r)
    strokes = plan_strokes(mask, r, angle, rng) if mask.mean() > 2e-4 else []
    paint_window = 0.85 * duration
    fade_t = min(0.25, 0.1 * duration)

    if not strokes:  # 变化太小，直接淡入
        pts = np.array([start_pos, start_pos], float)
        return Plan(pts, np.array([0.0, duration]), np.array([False]),
                    np.zeros((h, w), np.float32), np.full((h, w), duration, np.float32))

    travel_speedup = 3.0
    pts, paint, cost = [np.asarray(start_pos, float)], [], [0.0]
    for s in strokes:
        for seg, flag in ((np.array([pts[-1], s[0]]), False), (s, True)):
            for p in seg[1:]:
                L = float(np.hypot(*(p - pts[-1])))
                cost.append(cost[-1] + (L if flag else L / travel_speedup))
                pts.append(p)
                paint.append(flag)
    pts = np.array(pts)
    times = np.array(cost) / max(cost[-1], 1e-6) * paint_window
    painting = np.array(paint)

    reveal = np.full((h, w), np.inf, np.float32)
    thick = max(2, int(round(2 * r)))
    # 倒序绘制：较早的时间最后写入，从而保留"最早被扫到"的时间
    for i in np.flatnonzero(painting)[::-1]:
        p0 = tuple(int(round(c)) for c in pts[i])
        p1 = tuple(int(round(c)) for c in pts[i + 1])
        cv2.line(reveal, p0, p1, float(times[i]), thick)
    reveal[np.isinf(reveal) & mask] = paint_window
    fade = np.full((h, w), fade_t, np.float32)
    outside = np.isinf(reveal)
    reveal[outside] = 0
    fade[outside] = duration  # 区域外的细微变化在整段时间内慢慢过渡
    reveal = cv2.GaussianBlur(reveal, (0, 0), max(1.0, r * 0.08))
    return Plan(pts, times, painting, reveal, fade)


def streak_noise(h: int, w: int, angle: float, s: float, rng) -> np.ndarray:
    """沿笔触方向拉长的噪声，用来模拟鬃毛痕迹。"""
    n = rng.random((h, w), dtype=np.float32)
    L = max(9, int(31 * s) | 1)
    k = np.zeros((L, L), np.float32)
    c = L // 2
    th = math.radians(angle)
    cv2.line(k, (int(c - math.cos(th) * c), int(c - math.sin(th) * c)),
             (int(c + math.cos(th) * c), int(c + math.sin(th) * c)), 1.0, 1)
    k /= k.sum()
    n = cv2.filter2D(n, -1, k)
    n = (n - n.mean()) / (n.std() + 1e-6)
    return np.clip(1.0 + 0.35 * n, 0.4, 1.6).astype(np.float32)


# --------------------------------------------------------------------------- 画笔与字幕

class Brush:
    def __init__(self, s: float):
        self.s = s

    def sprite(self, color, width: float, tilt: float, lift: float):
        """返回 (RGBA 数组, 笔尖在数组中的坐标)。"""
        lift = float(lift)
        s = self.s * (1 + 0.08 * lift)
        bw = int(max(8, min(34, width)) * s)          # 鬃毛宽度
        fw = bw + int(4 * s)                           # 金属箍宽度
        hw = int(max(fw, 22 * s))                      # 笔杆宽度
        lb, lf, lh = int(48 * s), int(52 * s), int(330 * s)
        W = hw + int(16 * s)
        H = lb + lf + lh + int(10 * s)
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        cx = W / 2
        tip_y = H - 2
        # 笔杆（木色，向上渐细）
        y0, y1 = tip_y - lb - lf, tip_y - lb - lf - lh
        top_w = hw * 0.55
        dr.polygon([(cx - hw / 2, y0), (cx + hw / 2, y0), (cx + top_w / 2, y1 + top_w / 2),
                    (cx - top_w / 2, y1 + top_w / 2)], fill=(122, 46, 30, 255))
        dr.ellipse([cx - top_w / 2, y1, cx + top_w / 2, y1 + top_w], fill=(122, 46, 30, 255))
        dr.line([(cx - hw * 0.18, y0 - 4 * s), (cx - top_w * 0.18, y1 + top_w)],
                fill=(176, 92, 64, 255), width=max(1, int(3 * s)))
        # 金属箍
        fy0, fy1 = tip_y - lb, tip_y - lb - lf
        dr.polygon([(cx - fw / 2, fy0), (cx + fw / 2, fy0), (cx + hw / 2, fy1), (cx - hw / 2, fy1)],
                   fill=(176, 176, 172, 255))
        dr.line([(cx - fw * 0.2, fy0), (cx - hw * 0.2, fy1)], fill=(236, 236, 230, 255),
                width=max(1, int(3 * s)))
        for k in (0.3, 0.6):
            yy = fy0 + (fy1 - fy0) * k
            dr.line([(cx - hw / 2, yy), (cx + hw / 2, yy)], fill=(130, 130, 126, 255),
                    width=max(1, int(1.5 * s)))
        # 鬃毛（榛形笔头，蘸着当前颜色）
        col = tuple(int(c) for c in color)
        dr.polygon([(cx - bw / 2, fy0), (cx + bw / 2, fy0), (cx + bw * 0.42, tip_y - lb * 0.35),
                    (cx + bw * 0.12, tip_y), (cx - bw * 0.12, tip_y), (cx - bw * 0.42, tip_y - lb * 0.35)],
                   fill=col + (255,))
        rng = np.random.default_rng(int(width * 10))
        for _ in range(max(3, bw // 3)):
            x = cx + rng.uniform(-bw * 0.4, bw * 0.4)
            shade = rng.uniform(0.7, 1.25)
            c2 = tuple(int(np.clip(c * shade, 0, 255)) for c in col) + (255,)
            dr.line([(x, fy0), (cx + (x - cx) * 0.3, tip_y - 2)], fill=c2, width=1)
        # 旋转：PIL 逆时针为正，笔尖在底部中心
        rot = im.rotate(tilt, resample=Image.BICUBIC, expand=True)
        th = math.radians(tilt)
        vx, vy = cx - W / 2, tip_y - H / 2
        tx = vx * math.cos(th) + vy * math.sin(th) + rot.width / 2
        ty = -vx * math.sin(th) + vy * math.cos(th) + rot.height / 2
        # 投影：抬笔越高，影子越远越淡
        pad = int(80 * self.s)
        off = (int((10 + 36 * lift) * self.s), int((14 + 46 * lift) * self.s))
        out = Image.new("RGBA", (rot.width + pad * 2, rot.height + pad * 2), (0, 0, 0, 0))
        shadow_a = rot.split()[3].point(lambda v: int(v * (0.42 - 0.18 * lift)))
        shadow = Image.new("RGBA", rot.size, (10, 8, 6, 0))
        shadow.putalpha(shadow_a)
        out.alpha_composite(shadow, (pad + off[0], pad + off[1]))
        out = out.filter(ImageFilter.GaussianBlur((4 + 8 * lift) * self.s))
        out.alpha_composite(rot, (pad, pad))
        return np.asarray(out), (tx + pad, ty + pad)


def overlay(frame: np.ndarray, rgba: np.ndarray, x: int, y: int, opacity: float = 1.0) -> None:
    h, w = frame.shape[:2]
    sh, sw = rgba.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + sw, w), min(y + sh, h)
    if x0 >= x1 or y0 >= y1:
        return
    src = rgba[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32)
    a = src[..., 3:4] / 255.0 * opacity
    dst = frame[y0:y1, x0:x1]
    dst[:] = src[..., :3] * a + dst * (1 - a)


def find_font() -> tuple[str, int] | None:
    """返回 (字体文件, ttc 内下标)，优先西文字体。"""
    for p, idx in (("/System/Library/Fonts/Avenir Next.ttc", 5),  # Medium
                   ("/System/Library/Fonts/HelveticaNeue.ttc", 0),
                   ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
                   ("C:/Windows/Fonts/segoeui.ttf", 0)):
        if os.path.exists(p):
            return p, idx
    return None


def caption_sprite(lines: list[tuple[str, int]], s: float, font: tuple[str, int] | None) -> np.ndarray:
    fonts = []
    for text, size in lines:
        try:
            f = ImageFont.truetype(font[0], int(size * s), index=font[1]) if font else ImageFont.load_default(int(size * s))
        except OSError:
            f = ImageFont.load_default()
        fonts.append(f)
    boxes = [ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), t, font=f) for (t, _), f in zip(lines, fonts)]
    pad = int(14 * s)
    W = max(b[2] for b in boxes) + pad * 2
    H = sum(b[3] for b in boxes) + pad * (len(lines) + 1)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    y = pad
    for (text, _), f, b in zip(lines, fonts, boxes):
        dr.text((pad, y), text, font=f, fill=(245, 236, 214, 255))
        y += b[3] + pad
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    shadow.putalpha(im.split()[3].filter(ImageFilter.GaussianBlur(4 * s)).point(lambda v: int(v * 0.8)))
    shadow.alpha_composite(im)
    return np.asarray(shadow)


# --------------------------------------------------------------------------- 主流程

def smoothstep(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--svg", type=Path, default=HERE / "meisje-met-de-parel.svg")
    ap.add_argument("--out", type=Path, default=HERE / "output" / "meisje-met-de-parel-painting.mp4")
    ap.add_argument("--width", type=int, default=1080, help="视频宽度（高度按画面比例）")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--speed", type=float, default=1.0, help=">1 加速，<1 放慢")
    ap.add_argument("--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) - 1)))
    ap.add_argument("--no-captions", action="store_true", help="不显示步骤字幕")
    ap.add_argument("--preview", action="store_true", help="540 宽、24fps 的快速预览")
    ap.add_argument("--crf", type=int, default=18)
    args = ap.parse_args()
    if args.preview:
        args.width, args.fps = 540, 24
        if args.out == ap.get_default("out"):
            args.out = args.out.with_name("meisje-met-de-parel-painting-preview.mp4")

    root = ET.parse(args.svg).getroot()
    vb = [float(x) for x in root.get("viewBox").split()]
    w = args.width // 2 * 2
    h = int(round(w * vb[3] / vb[2] / 2)) * 2
    del root
    s = w / 1080.0
    fps = args.fps

    paths, unit_stage = render_keyframes(args.svg, w, h, args.jobs)

    canvas = canvas_texture(w, h, s)
    rng = np.random.default_rng(2026)
    brush = Brush(s)
    font = find_font()
    captions = {} if args.no_captions else {
        i: caption_sprite([(st.caption, 30)], s, font) for i, st in enumerate(STAGES)}
    title = None if args.no_captions else caption_sprite([(FINAL_TITLE, 40), (FINAL_SUBTITLE, 24)], s, font)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "medium",
         "-crf", str(args.crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(args.out)],
        stdin=subprocess.PIPE)

    n_frames = 0

    def emit(frame: np.ndarray) -> None:
        nonlocal n_frames
        ff.stdin.write(np.clip(frame, 0, 255).astype(np.uint8).tobytes())
        n_frames += 1

    def draw_caption(frame, sprite, alpha):
        if sprite is not None and alpha > 0.01:
            overlay(frame, sprite, int(24 * s), h - sprite.shape[0] - int(20 * s), alpha)

    offscreen = np.array([w * 1.15, h * 0.25])
    pos = offscreen.copy()
    paint_color = np.array([200, 180, 150], np.float32)
    current = load_keyframe(paths[0], canvas)

    # 片头：空白画布
    for _ in range(int(0.8 * fps)):
        emit(current.copy())

    t_start = time.time()
    n_units = len(unit_stage)
    for k in range(n_units):
        si = unit_stage[k]
        st = STAGES[si]
        first_of_stage = k == 0 or unit_stage[k - 1] != si
        last_of_stage = k == n_units - 1 or unit_stage[k + 1] != si
        r = st.radius * s
        D = st.seconds / args.speed
        nxt = load_keyframe(paths[k + 1], canvas)
        plan = plan_chunk(current, nxt, r, st.angle, D, pos, rng)
        streak = streak_noise(h, w, st.angle, s, rng)
        diff = nxt - current
        inv_fade = (1.0 / plan.fade) * streak

        n = max(1, int(round(D * fps)))
        prev_xy = plan.pts[0]
        for i in range(n):
            t = (i + 1) / fps
            alpha = np.clip((t - plan.reveal) * inv_fade, 0, 1)
            frame = current + diff * alpha[..., None]

            # 画笔位置
            tc = min(t, plan.times[-1])
            j = int(np.clip(np.searchsorted(plan.times, tc, side="right") - 1, 0, len(plan.pts) - 2))
            t0, t1 = plan.times[j], plan.times[j + 1]
            f = 0.0 if t1 <= t0 else (tc - t0) / (t1 - t0)
            xy = plan.pts[j] + (plan.pts[j + 1] - plan.pts[j]) * f
            painting = bool(plan.painting[j]) and t <= plan.times[-1]
            if painting:
                lift = 0.0
                xi, yi = int(np.clip(xy[0], 0, w - 1)), int(np.clip(xy[1], 0, h - 1))
                c = nxt[max(0, yi - 2):yi + 3, max(0, xi - 2):xi + 3].reshape(-1, 3).mean(0)
                paint_color = paint_color * 0.6 + c * 0.4
            else:
                # 抬笔：在移动段内画一道弧
                if t > plan.times[-1]:
                    lift = smoothstep((t - plan.times[-1]) / max(D * 0.1, 1e-3)) * 0.6
                else:
                    a0 = j
                    while a0 > 0 and not plan.painting[a0 - 1]:
                        a0 -= 1
                    a1 = j
                    while a1 < len(plan.painting) - 1 and not plan.painting[a1 + 1]:
                        a1 += 1
                    span = plan.times[a1 + 1] - plan.times[a0]
                    g = 0.0 if span <= 0 else (tc - plan.times[a0]) / span
                    lift = math.sin(math.pi * g) * min(1.0, span * 4)
            vx = (xy[0] - prev_xy[0]) * fps
            prev_xy = xy
            tilt = -32 - 8 * math.tanh(vx / (600 * s))
            spr, (tx, ty) = brush.sprite(paint_color, st.radius * 1.1, tilt, lift)
            ox, oy = -lift * 18 * s, -lift * 26 * s
            overlay(frame, spr, int(round(xy[0] - tx + ox)), int(round(xy[1] - ty + oy)))

            if si in captions:
                ca = 1.0
                if first_of_stage:
                    ca = min(ca, smoothstep(i / (0.4 * fps)))
                if last_of_stage:
                    ca = min(ca, smoothstep((n - i) / (0.4 * fps)))
                draw_caption(frame, captions[si], ca)
            emit(frame)
        pos = xy
        current = nxt
        elapsed = time.time() - t_start
        print(f"  [{k + 1}/{n_units}] {st.caption}  已输出 {n_frames} 帧  ({elapsed:.0f}s)", flush=True)

    # 片尾：画笔离场，停留在完成的画面上
    exit_frames = int(1.2 * fps)
    for i in range(exit_frames):
        g = smoothstep((i + 1) / exit_frames)
        xy = pos + (np.array([w * 1.2, -h * 0.1]) - pos) * g
        frame = current.copy()
        spr, (tx, ty) = brush.sprite(paint_color, 20, -32, 0.6 + 0.4 * math.sin(math.pi * g))
        overlay(frame, spr, int(xy[0] - tx), int(xy[1] - ty))
        emit(frame)
    for i in range(int(3.0 * fps)):
        frame = current.copy()
        draw_caption(frame, title, smoothstep(i / (0.8 * fps)))
        emit(frame)

    ff.stdin.close()
    if ff.wait() != 0:
        sys.exit("ffmpeg 编码失败")
    print(f"完成：{args.out}  （{w}x{h}，{n_frames / fps:.1f}s，{n_frames} 帧）")


if __name__ == "__main__":
    main()
