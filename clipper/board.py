"""One numbered picture of all the suggested clips, for choosing between them."""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

_ROW_HEIGHT = 360
_MAX_WIDTH = 1600
_GAP = 12


def save_board(frames: Sequence[bytes], path: Path) -> None:
    """Lay the JPEG `frames` out in rows, numbered from 1, and save them as one JPEG."""
    tiles = [_numbered_tile(number, frame) for number, frame in enumerate(frames, start=1)]
    positions: list[tuple[int, int]] = []
    x = y = _GAP
    for tile in tiles:
        if x > _GAP and x + tile.width + _GAP > _MAX_WIDTH:
            x, y = _GAP, y + _ROW_HEIGHT + _GAP
        positions.append((x, y))
        x += tile.width + _GAP

    width = max(left + tile.width for tile, (left, _) in zip(tiles, positions, strict=True)) + _GAP
    board = Image.new("RGB", (width, y + _ROW_HEIGHT + _GAP), "white")
    for tile, position in zip(tiles, positions, strict=True):
        board.paste(tile, position)
    path.parent.mkdir(parents=True, exist_ok=True)
    board.save(path, quality=90)


def _numbered_tile(number: int, frame: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(frame)).convert("RGB")
    tile = image.resize((round(image.width * _ROW_HEIGHT / image.height), _ROW_HEIGHT))
    draw = ImageDraw.Draw(tile)
    draw.rectangle((0, 0, 60, 50), fill="black")
    draw.text((30, 25), str(number), fill="white", font=ImageFont.load_default(size=34), anchor="mm")
    return tile
