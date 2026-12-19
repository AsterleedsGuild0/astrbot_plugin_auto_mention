import base64
import io
import os
import threading
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import twemoji
from .store import require

MAX_BYTES = 5 * 1024 * 1024


def decode(text):
    require(
        isinstance(text, str) and len(text) <= (MAX_BYTES + 2) // 3 * 4,
        "图片超过 5 MiB",
    )
    return base64.b64decode(text, validate=True)


def encode(data):
    return base64.b64encode(data).decode("ascii")


async def from_qq(url):
    if url.startswith("base64://"):
        return decode(url[9:])
    parsed = urlsplit(url)
    require(
        parsed.scheme in ("http", "https")
        and parsed.hostname
        in {"gchat.qpic.cn", "multimedia.nt.qq.com.cn", "c2cpicdw.qpic.cn", "p.qpic.cn"}
        and not parsed.port
        and not parsed.username,
        "无法读取该表情，请通过面板上传图片",
    )
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session,
        session.get(
            parsed._replace(scheme="https").geturl(), allow_redirects=False
        ) as response,
    ):
        require(response.status == 200, "图片下载失败，请改用面板上传")
        data = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            data.extend(chunk)
            require(len(data) <= MAX_BYTES, "图片超过 5 MiB")
        return bytes(data)


def normalize(raw):
    require(0 < len(raw) <= MAX_BYTES, "图片为空或超过 5 MiB")
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP", "GIF"]) as src:
            require(src.width * src.height <= 16_000_000, "图片超过 1600 万像素")
            animated = getattr(src, "is_animated", False)
            im = ImageOps.exif_transpose(src).convert("RGBA")
            im.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            im.info.clear()
            out = io.BytesIO()
            im.save(out, "PNG")
            return out.getvalue(), animated
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("图片损坏或格式不支持") from exc


def thumbnail(raw):
    with Image.open(io.BytesIO(raw)) as src:
        src.thumbnail((96, 96))
        out = io.BytesIO()
        src.save(out, "PNG")
        return out.getvalue()


@lru_cache(maxsize=1)
def font_path():
    for path in (
        os.getenv("AUTOMENTION_FONT"),
        Path(__file__).resolve().parents[1] / "assets" / "NotoSansSC.ttf",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ):
        if path and Path(path).is_file():
            try:
                ImageFont.truetype(str(path), 22)
            except OSError:
                continue
            return str(path)
    raise OSError("未安装中文字体")


def font_status():
    try:
        return (
            "内置 Noto Sans SC"
            if Path(font_path()).name == "NotoSansSC.ttf"
            else "系统或指定字体"
        )
    except OSError:
        return "字体不可用，将以文字回复"


_fonts = threading.local()


@lru_cache(maxsize=1)
def _font_bytes(path):
    return Path(path).read_bytes()


def _typefaces():
    path = font_path()
    if getattr(_fonts, "path", None) != path:
        # Windows 上 FreeType 会持续占用路径加载的字体，阻止宿主替换插件。
        data = _font_bytes(path) if os.name == "nt" else None
        fonts = []
        for size, weight in ((42, 700), (28, 450), (22, 600)):
            source = io.BytesIO(data) if data is not None else path
            font = ImageFont.truetype(source, size)
            if Path(path).name == "NotoSansSC.ttf":
                font.set_variation_by_axes([weight])
            fonts.append(font)
        _fonts.faces = fonts
        _fonts.path = path
    return _fonts.faces


def _wrap(text, font, limit=690):
    runs = []
    start = offset = 0
    x = width = 0
    for unit, icon in twemoji.units(text):
        advance = font.size + 2 if icon else font.getlength(unit)
        wrap = width + advance > limit
        if (wrap or icon) and start < offset:
            runs.append((x, text[start:offset], None))
            start = offset
        if wrap:
            yield runs
            runs = []
            x = width = 0
        offset += len(unit)
        if icon:
            runs.append((width, None, icon))
            start = offset
            x = width + advance
        width += advance
    if start < offset:
        runs.append((x, text[start:offset], None))
    if runs:
        yield runs


def _canvas(total, theme, badge, small):
    require(total <= 8000, "内容过长")
    bg, surface, ink, accent = (
        ("#111b2d", "#1b2b42", "#eef6ff", "#75dbcd")
        if theme == "dark"
        else ("#e5eff8", "#ffffff", "#16304a", "#097c77")
    )
    canvas = Image.new("RGB", (820, total), bg)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((20, 20, 800, total - 20), 32, fill=surface)
    draw.rounded_rectangle((56, 55, 68, 78), 6, fill=accent)
    draw.text((82, 66), "AUTO MENTION", font=small, fill=accent, anchor="lm")
    draw.text((760, 66), badge, font=small, fill=accent, anchor="rm")
    return canvas, draw, ink, accent, bg


def _line(canvas, draw, runs, font, ink, left, y):
    baseline = y - font.getbbox("中", anchor="ls")[1]
    for x, text, icon in runs:
        if icon:
            symbol = twemoji.image(icon, font.size)
            canvas.paste(symbol, (left + 1 + round(x), y - 1), symbol)
        else:
            draw.text((left + x, baseline), text, font=font, fill=ink, anchor="ls")


def _jpeg(canvas):
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=91)
    return out.getvalue()


def _help_card(sections, theme):
    head, normal, small = _typefaces()
    layout = []
    y = 166
    for heading, rows in sections:
        layout.append((y, heading, None))
        y += 56
        for label, example in rows:
            for runs in _wrap(example, normal, 490):
                layout.append((y, label, runs))
                label = ""
                y += 42
        y += 14

    canvas, draw, ink, accent, tint = _canvas(y + 32, theme, "自动艾特助手", small)
    draw.text((56, 104), "召集指南", font=head, fill=ink, anchor="lt")
    draw.text((760, 137), "把「开黑」换成任务名", font=small, fill=ink, anchor="rs")
    for top, label, runs in layout:
        if runs is None:
            draw.rounded_rectangle((50, top, 770, top + 42), 10, fill=tint)
            draw.text((66, top + 21), label, font=small, fill=accent, anchor="lm")
        else:
            draw.text((66, top + 13), label, font=small, fill=ink, anchor="lm")
            _line(canvas, draw, runs, normal, ink, 260, top)
    return _jpeg(canvas)


def help_message(sections, theme):
    lines = ["召集指南 · 把「开黑」换成任务名"]
    for heading, rows in sections:
        lines.append(f"\n【{heading}】")
        lines.extend(f"{label}：{example}" for label, example in rows)
    fallback = "\n".join(lines)
    try:
        data = _help_card(sections, theme)
    except (OSError, ValueError):
        return fallback
    return [{"type": "image", "data": {"file": "base64://" + encode(data)}}], fallback


def render(title, body, badge, theme="light", photo=None):
    head, normal, small = _typefaces()
    image = None
    if photo:
        try:
            image = Image.open(io.BytesIO(photo)).convert("RGBA")
            image.thumbnail((708, 600), Image.Resampling.LANCZOS)
        except (OSError, ValueError):
            image = None
    lines = []
    for paragraph, font, height in [(title, head, 60), (body, normal, 43)]:
        for text in paragraph.splitlines():
            if not text.strip():
                continue
            lines.extend((runs, font, height) for runs in _wrap(text, font))
    total = 160 + sum(row[2] for row in lines) + (image.height + 24 if image else 0)
    canvas, draw, ink, _, _ = _canvas(total, theme, badge, small)
    y = 104
    for runs, font, height in lines:
        if image and font == normal:
            canvas.paste(image, ((820 - image.width) // 2, y), image)
            y += image.height + 24
            image = None
        _line(canvas, draw, runs, font, ink, 56, y)
        y += height
    return _jpeg(canvas)


def message(title, body, badge, theme, photo, ids=()):
    try:
        data = render(title, body, badge, theme, photo)
        parts = [{"type": "image", "data": {"file": "base64://" + encode(data)}}]
    except (OSError, ValueError):
        parts = [{"type": "text", "data": {"text": f"{badge} · {title}\n{body}"}}]
    for index, uid in enumerate(ids):
        if index:
            parts.append({"type": "text", "data": {"text": " "}})
        parts.append({"type": "at", "data": {"qq": uid}})
    return parts
