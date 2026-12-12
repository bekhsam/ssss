from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402


def make_chart_png(samples: list[tuple[float, float]], entry: float, title: str, marks: list[str]) -> bytes:
    if len(samples) < 2 or entry <= 0:
        raise ValueError("need at least 2 samples and a positive entry price")
    t0 = samples[0][0]
    xs = [(t - t0) / 60 for t, _ in samples]
    ys = [p / entry for _, p in samples]
    fig, ax = plt.subplots(figsize=(7, 4), dpi=140)
    fig.patch.set_facecolor("#0e1116")
    ax.set_facecolor("#0e1116")
    ax.plot(xs, ys, color="#2ee59d", linewidth=2)
    ax.axhline(1.0, color="#8b949e", linestyle="--", linewidth=1)
    ax.text(xs[0], 1.0, " entry (x1)", color="#8b949e", va="bottom", fontsize=8)
    ax.set_title(f"{title}   {' '.join(marks)}", color="white", fontsize=11)
    ax.set_xlabel("minutes since first price", color="#8b949e")
    ax.set_ylabel("multiple of entry price", color="#8b949e")
    ax.tick_params(colors="#8b949e")
    for s in ax.spines.values():
        s.set_color("#30363d")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def make_milestone_gif(label: str, up: bool = True) -> bytes:
    bg = (14, 40, 28) if up else (48, 16, 16)
    fg = (46, 229, 157) if up else (255, 90, 90)
    frames = []
    for i in range(14):
        size = 90 + int(40 * abs((i % 14) - 7) / 7)
        img = Image.new("RGB", (480, 270), bg)
        d = ImageDraw.Draw(img)
        d.text((240, 135), label, font=_font(size), fill=fg, anchor="mm")
        frames.append(img)
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=70, loop=0)
    return buf.getvalue()
