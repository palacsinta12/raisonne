"""Quality tiers by long edge (SPEC: Image sources and licensing)."""
from __future__ import annotations

from ..model import Image

GOOD_MIN = 3000
EXCELLENT_MIN = 6000


def tier(image: Image) -> str | None:
    if not image.width_px or not image.height_px:
        return None
    edge = max(image.width_px, image.height_px)
    if edge >= EXCELLENT_MIN:
        return "excellent"
    if edge >= GOOD_MIN:
        return "good"
    return "basic"


def best(images: list[Image]) -> Image | None:
    sized = [i for i in images if i.width_px and i.height_px]
    return max(sized, key=lambda i: max(i.width_px, i.height_px), default=None)
