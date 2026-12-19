import io
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile

from PIL import Image


@lru_cache(maxsize=1)
def _archive():
    # 缓存内存副本，不在 Windows 上长期占用插件文件。
    path = Path(__file__).resolve().parents[1] / "assets" / "twemoji.zip"
    archive = ZipFile(io.BytesIO(path.read_bytes()))
    root = {}
    for name in archive.namelist():
        node = root
        for code in name.removesuffix(".png").split("-"):
            if code != "fe0f":
                node = node.setdefault(chr(int(code, 16)), {})
        node[None] = name
    return archive, root


def units(text):
    """逐字排版，优先取最长的组合表情，保留显式文本样式。"""
    _, root = _archive()
    i = 0
    while i < len(text):
        node = root
        end, icon = i + 1, None
        j = i
        while j < len(text) and text[j] in node:
            node = node[text[j]]
            j += 1
            if text.startswith("\ufe0e", j):
                break
            if text.startswith("\ufe0f", j):
                j += 1
            if None in node:
                end, icon = j, node[None]
        yield text[i:end], icon
        i = end


@lru_cache(maxsize=256)
def image(name, size):
    archive, _ = _archive()
    with Image.open(io.BytesIO(archive.read(name))) as source:
        return source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
