import base64
import io
import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from PIL import Image, ImageDraw, ImageFont, ImageOps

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
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ):
        if path and Path(path).is_file():
            return path
    raise OSError("未安装中文字体")


def render(title, body, badge, theme="light", photo=None):
    dark = theme == "dark"
    bg, surface, ink, accent = (
        ("#111b2d", "#1b2b42", "#eef6ff", "#75dbcd")
        if dark
        else ("#e5eff8", "#ffffff", "#16304a", "#097c77")
    )
    head, normal, small = [ImageFont.truetype(font_path(), n) for n in (42, 28, 22)]
    image = None
    if photo:
        image = Image.open(io.BytesIO(photo)).convert("RGBA")
        image.thumbnail((708, 600), Image.Resampling.LANCZOS)
    lines = []
    for paragraph, font, height in [(title, head, 60), (body, normal, 43)]:
        for text in paragraph.splitlines():
            line, width = "", 0
            for char in text:
                w = font.getlength(char)
                if width + w > 690:
                    lines.append((line, font, height))
                    width, line = 0, ""
                line += char
                width += w
            lines.append((line, font, height))
    total = 160 + sum(row[2] for row in lines) + (image.height + 24 if image else 0)
    require(total <= 8000, "内容过长")
    canvas = Image.new("RGB", (820, total), bg)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((20, 20, 800, total - 20), 32, fill=surface)
    draw.rounded_rectangle((56, 55, 68, 78), 6, fill=accent)
    draw.text((82, 66), "AUTO MENTION", font=small, fill=accent, anchor="lm")
    draw.text((760, 66), badge, font=small, fill=accent, anchor="rm")
    y = 104
    for text, font, height in lines:
        if image and font == normal:
            canvas.paste(image, ((820 - image.width) // 2, y), image)
            y += image.height + 24
            image = None
        draw.text((56, y), text, font=font, fill=ink, anchor="lt")
        y += height
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=91)
    return out.getvalue()


def message(title, body, badge, theme, photo, ids=()):
    try:
        data = render(title, body, badge, theme, photo)
        parts = [{"type": "image", "data": {"file": "base64://" + encode(data)}}]
    except (OSError, ValueError):
        parts = [{"type": "text", "data": {"text": f"{badge} · {title}\n{body}"}}]
    return parts + [{"type": "at", "data": {"qq": uid}} for uid in ids]
