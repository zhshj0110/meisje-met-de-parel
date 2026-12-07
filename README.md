# Meisje met de parel

[中文说明](README_CN.md)

A vector reconstruction of Johannes Vermeer's *Girl with a Pearl Earring* (c. 1665, Mauritshuis, The Hague) as a single SVG file, generated and refined by AI models.

<table>
<tr>
<th>Reference photograph (<a href="https://commons.wikimedia.org/wiki/File:Meisje_met_de_parel.jpg">Wikimedia Commons</a>)</th>
<th>This SVG, rendered in Chrome</th>
</tr>
<tr>
<td><img src="assets/wikipedia.jpg" alt="Reference photograph from Wikimedia Commons" height="520"></td>
<td><img src="assets/preview.jpg" alt="Chrome render of the SVG" height="520"></td>
</tr>
</table>

The photograph on the left is [`Meisje met de parel.jpg`](https://commons.wikimedia.org/wiki/File:Meisje_met_de_parel.jpg) from Wikimedia Commons, 4095 × 4794 px. It is the reference the SVG was generated from, and all figures below are measured against it.


## What the picture shows

`meisje-met-de-parel.svg` is pure vector: 35,439 paths and 20,640 linear gradients, with no embedded bitmap. It renders at 4095 × 4794 px and is built up in layers, roughly the way the painting was:

| Layer (`id`) | Content |
|---|---|
| `underpainting` | Small gradient-filled triangles for the background, jacket and collar, face and neck, and turban |
| `tonal-glazes` | Broad tonal corrections on top of the underpainting |
| `brushwork` | Faint light marks following the brush strokes |
| `craquelure` | The crack network of the varnish and paint |
| `paint-surface` | Fine light marks and dark creases traced at source resolution, 12 intensity levels each |
| `colour-glazes` | Translucent colour patches that recover local pigment variation |

Measured pixel by pixel against the reference photograph at full size:

| Renderer | PSNR | SSIM |
|---|---|---|
| Chrome, GPU raster | 35.95 dB | 0.9663 |
| Chrome, software raster | 35.69 dB | 0.9608 |


## How it was made

1. **GPT-6.2-Astra** generated the whole picture from the reference photograph.
2. **Claude Fable 5.2** reviewed that file against the reference and found that it rendered differently depending on the rasteriser. The `paint-surface` layer stacked up to a dozen nearly transparent shapes on the same pixel, and 8-bit compositing rounds each of those blends. Chrome's software raster came out about 2 levels too dark overall (34.35 dB, SSIM 0.8990), while GPU raster dropped the weakest levels in dark areas.
3. Claude Fable 5.2 rewrote the two `paint-surface` groups as luminance masks. The levels are now painted as opaque greys inside a `<mask>` and each pixel is blended once. The path geometry is untouched. The result is `meisje-met-de-parel.svg`.

| | GPT-6.2-Astra's original | After the fix |
|---|---|---|
| Chrome, GPU raster | 35.87 dB / 0.9625 | 35.95 dB / 0.9663 |
| Chrome, software raster | 34.35 dB / 0.8990 | 35.69 dB / 0.9608 |


## Checking the fidelity yourself

`evaluate.py` renders the SVG with headless Chrome, once with GPU raster and once with software raster, and prints PSNR, SSIM, mean absolute error and bias against a reference image of the same size.

```sh
python evaluate.py /path/to/reference.jpg                      # scores meisje-met-de-parel.svg
python evaluate.py /path/to/reference.jpg some-other.svg
```

It looks for Chrome at the macOS default location; set `CHROME=/path/to/chrome` to use another one. The reference is not included at full size in this repository; download the original file from [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Meisje_met_de_parel.jpg).


## The painting video

<a href="assets/painting.mp4"><img src="assets/painting.gif" alt="A brush painting the picture layer by layer" width="360"></a>

The preview above runs at 3× speed. The full video is [`assets/painting.mp4`](assets/painting.mp4): 54 seconds, 1080 × 1264, 30 fps.

`paint_video.py` turns the SVG into a video of a brush painting the picture, layer by layer
(background → ground → jacket → face → turban → glazes → brushwork → craquelure → paint surface → colour glazes).
To render it yourself you need `ffmpeg` on the PATH.

```sh
python paint_video.py            # output/meisje-met-de-parel-painting.mp4, 1080 wide, 30 fps
python paint_video.py --preview  # 540 wide, 24 fps, quick check
```

Other options: `--width`, `--fps`, `--speed` (e.g. `1.5` is 1.5× faster), `--no-captions`, `--jobs`.
Keyframes rendered from the SVG are cached in `work/`, so a second run only re-composes the video.


## Assets and credits

| File | What it is | Made by |
|---|---|---|
| `meisje-met-de-parel.svg` | The vector reconstruction, with the `paint-surface` layer rebuilt as masks | GPT-6.2-Astra (geometry), Claude Fable 5.2 (compositing fix) |
| `meisje-met-de-parel.png` | Chrome render of the current SVG at 4095 × 4794 | — |
| `assets/preview.jpg` | The same render, 1200 px wide | — |
| `assets/wikipedia.jpg` | The reference photograph, reduced to 1200 px wide, for the comparison above | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Meisje_met_de_parel.jpg), public domain, credited there to the Mauritshuis website |
| `assets/painting.mp4` | Painting-process video made by `paint_video.py` from the current SVG | — |
| `assets/painting.gif` | The same video at 3× speed, 360 px wide, for the preview above | — |
| `evaluate.py` | Fidelity check against a reference image | Claude Fable 5.2 |
| `paint_video.py` | Painting-process video generator | — |

The painting itself is in the public domain.

The SVG is stored with [Git LFS](https://git-lfs.com) because it is larger than GitHub's 100 MB file limit. Install Git LFS before cloning, or you will get a pointer file instead of the picture.


## Known shortcomings

- **Size.** The SVG is 107 MB. Chrome takes about 15 seconds to render it, and lighter viewers may not open it at all.
- **Softness at 100%.** At normal viewing size it is hard to tell from the reference. Zoomed to full resolution it is slightly softer, and the finest cracks and paint grain are smoothed out. The largest remaining errors are in the craquelure on the lit side of the face and the turban, the fold edges of the yellow cloth, and the collar outline.
- **Renderer coverage.** Verified in Chrome (GPU and software raster) and resvg. Safari, Firefox, librsvg and Inkscape have not been tested.
- **Software raster.** A small dark bias (about 0.6 levels) remains in Chrome's software raster.
