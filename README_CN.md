# 戴珍珠耳环的少女

[English](README.md)

用单个 SVG 文件矢量重建约翰内斯·维米尔的《戴珍珠耳环的少女》（约 1665 年，海牙莫瑞泰斯皇家美术馆藏），由 AI 模型生成并修正。

<table>
<tr>
<th>参考照片（<a href="https://commons.wikimedia.org/wiki/File:Meisje_met_de_parel.jpg">维基共享资源</a>）</th>
<th>本 SVG 的 Chrome 渲染</th>
</tr>
<tr>
<td><img src="assets/wikipedia.jpg" alt="维基共享资源上的参考照片" height="520"></td>
<td><img src="assets/preview.jpg" alt="SVG 的 Chrome 渲染结果" height="520"></td>
</tr>
</table>

左边的照片是维基共享资源上的 [`Meisje met de parel.jpg`](https://commons.wikimedia.org/wiki/File:Meisje_met_de_parel.jpg)，4095 × 4794 像素。SVG 就是根据它生成的，下面的所有指标也都是对照它测得的。


## 画面内容

`meisje-met-de-parel.svg` 是纯矢量文件：35,439 条路径、20,640 个线性渐变，没有内嵌位图。渲染尺寸为 4095 × 4794 像素，按接近真实作画的顺序分层：

| 图层（`id`） | 内容 |
|---|---|
| `underpainting` | 渐变填充的小三角形，铺出背景、外衣和衣领、面部和颈部、头巾 |
| `tonal-glazes` | 叠在底层之上的大面积明暗修正 |
| `brushwork` | 顺着笔触走向的浅色痕迹 |
| `craquelure` | 漆面和颜料层的裂纹网 |
| `paint-surface` | 按原图分辨率描出的细小亮痕和暗褶，亮、暗各 12 级 |
| `colour-glazes` | 半透明色块，还原局部的颜料色彩变化 |

与原始尺寸的参考照片逐像素对比：

| 渲染方式 | PSNR | SSIM |
|---|---|---|
| Chrome，GPU 光栅 | 35.95 dB | 0.9663 |
| Chrome，软件光栅 | 35.69 dB | 0.9608 |


## 制作过程

1. **GPT-6.2-Astra** 根据参考照片生成了整幅图。
2. **Claude Fable 5.2** 把这个文件和参考图逐像素对比，发现不同光栅器的渲染结果不一致。`paint-surface` 层在同一个像素上最多叠了十几层接近透明的形状，而 8 位合成每混合一次就舍入一次。Chrome 的软件光栅因此整体偏暗约 2 级（34.35 dB，SSIM 0.8990），GPU 光栅则在暗部丢掉了最弱的几级。
3. Claude Fable 5.2 把 `paint-surface` 的两组叠层改写成亮度蒙版：各级在 `<mask>` 里用不透明灰度绘制，每个像素只混合一次。路径几何没有改动。结果就是 `meisje-met-de-parel.svg`。

| | GPT-6.2-Astra 的原始版本 | 修复后 |
|---|---|---|
| Chrome，GPU 光栅 | 35.87 dB / 0.9625 | 35.95 dB / 0.9663 |
| Chrome，软件光栅 | 34.35 dB / 0.8990 | 35.69 dB / 0.9608 |


## 自己验证还原度

`evaluate.py` 用 headless Chrome 渲染 SVG（GPU 光栅和软件光栅各一次），并对照同尺寸的参考图输出 PSNR、SSIM、平均绝对误差和平均偏差。

```sh
python evaluate.py /path/to/reference.jpg                      # 评估 meisje-met-de-parel.svg
python evaluate.py /path/to/reference.jpg some-other.svg
```

脚本默认使用 macOS 上 Chrome 的默认安装位置，可用 `CHROME=/path/to/chrome` 指定其他路径。本仓库不包含原始尺寸的参考图，请从[维基共享资源](https://commons.wikimedia.org/wiki/File:Meisje_met_de_parel.jpg)下载原文件。


## 作画视频

<a href="assets/painting.mp4"><img src="assets/painting.gif" alt="画笔逐层作画的过程" width="360"></a>

上面的预览是 3 倍速。完整视频见 [`assets/painting.mp4`](assets/painting.mp4)：54 秒，1080 × 1264，30 fps。

`paint_video.py` 把 SVG 合成为一段画笔逐层作画的视频
（背景 → 底色 → 外衣 → 面部 → 头巾 → 罩染 → 笔触 → 裂纹 → 颜料表面 → 色彩罩染）。
自己渲染需要 `ffmpeg` 在 PATH 中。

```sh
python paint_video.py            # output/meisje-met-de-parel-painting.mp4，1080 宽，30 fps
python paint_video.py --preview  # 540 宽，24 fps，快速预览
```

其他选项：`--width`、`--fps`、`--speed`（如 `1.5` 表示加速 1.5 倍）、`--no-captions`、`--jobs`。
从 SVG 渲染出的关键帧缓存在 `work/`，再次运行时只需重新合成视频。


## 文件与署名

| 文件 | 说明 | 作者 |
|---|---|---|
| `meisje-met-de-parel.svg` | 矢量重建，`paint-surface` 层改为蒙版 | GPT-6.2-Astra（几何），Claude Fable 5.2（合成修复） |
| `meisje-met-de-parel.png` | 当前 SVG 的 Chrome 渲染，4095 × 4794 | — |
| `assets/preview.jpg` | 同一渲染结果，1200 像素宽 | — |
| `assets/wikipedia.jpg` | 参考照片，缩小到 1200 像素宽，用于上面的对比 | [维基共享资源](https://commons.wikimedia.org/wiki/File:Meisje_met_de_parel.jpg)，公有领域，该页面标注来源为莫瑞泰斯皇家美术馆网站 |
| `assets/painting.mp4` | `paint_video.py` 用当前 SVG 生成的作画过程视频 | — |
| `assets/painting.gif` | 同一视频的 3 倍速版本，360 像素宽，用于上面的预览 | — |
| `evaluate.py` | 对照参考图的还原度评估 | Claude Fable 5.2 |
| `paint_video.py` | 作画过程视频生成器 | — |

画作本身属于公有领域。

SVG 文件超过了 GitHub 的 100 MB 单文件上限，因此用 [Git LFS](https://git-lfs.com) 存储。克隆前请先安装 Git LFS，否则拿到的是指针文件而不是图。


## 已知不足

- **体积。** SVG 有 107 MB，Chrome 渲染一次约 15 秒，轻量的查看器可能打不开。
- **100% 放大时偏软。** 正常观看尺寸下很难和参考图区分。放大到原始分辨率后略软，最细的裂纹和颜料颗粒被抹平。剩余误差主要在脸部亮面和头巾的裂纹、黄色垂布的褶皱边缘、衣领轮廓。
- **渲染器覆盖。** 已在 Chrome（GPU 和软件光栅）和 resvg 中验证。Safari、Firefox、librsvg、Inkscape 未测试。
- **软件光栅。** Chrome 软件光栅下仍有轻微偏暗（约 0.6 级）。
