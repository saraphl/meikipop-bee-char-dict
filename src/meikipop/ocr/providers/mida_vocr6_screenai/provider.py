# meikipop/ocr/providers/mida_vocr6_screenai/provider.py
"""mida + VOCR6, with Chrome Screen AI as a second opinion on the kana and kanji VOCR6 is unsure of: see README.md."""
import logging
import re
from typing import List, NamedTuple, Optional, Set, Tuple

import numpy as np
from PIL import Image

from meikipop.ocr.providers.mida_vocr6 import vocr_onnx as V
from meikipop.ocr.providers.mida_vocr6.line_crops import LineCrop, cell_boxes
from meikipop.ocr.providers.mida_vocr6.provider import MidaVocr6Provider
from meikipop.ocr.providers.screenai.provider import ScreenAiOcr

logger = logging.getLogger(__name__)

THRESHOLD = 0.95  # VOCR6 kana and kanji below this confidence get a second opinion
MARGIN = 0.0  # Screen AI must beat VOCR6's confidence by more than this to replace a character
PAD = 0.5  # context around each unsure line for Screen AI, in line thicknesses
MAX_PIXELS = 4_000_000  # larger reads are scaled down, as by the Screen AI provider

KANA_KANJI = re.compile(r'[぀-ゟァ-ヺー-ヿ㐀-䶿一-鿿豈-﫿々〆〇]')  # without ゠ and ・


class Symbol(NamedTuple):
    """A Screen AI character: its center, its box and the center of its line, in screenshot pixels."""
    text: str
    conf: float
    x: float
    y: float
    line_x: float
    line_y: float
    box: Tuple[float, float, float, float]


class MidaVocr6ScreenAiProvider(MidaVocr6Provider):
    NAME = "mida + VOCR6 + Screen AI (local)"

    def __init__(self):
        super().__init__()
        self.screen_ai = ScreenAiOcr()
        self._logged: Set[str] = set()  # the last scan's replacements, so auto scan doesn't repeat them

    def _refine(self, rgb: np.ndarray, lines: List[Tuple[LineCrop, List[V.Char]]]):
        unsure = [(crop, chars) for crop, chars in lines if any(_unsure(c) for c in chars)]
        changed = []
        if unsure:
            try:
                symbols = self._read(rgb, _around([crop for crop, _ in unsure], *rgb.shape[1::-1]))
                for crop, chars in unsure:  # one line at a time, so a failure keeps earlier lines' changes logged
                    changed += _merge(crop, chars, symbols)
            except Exception as e:
                logger.warning(f"Screen AI second opinion failed: {e}")
        for r in changed:
            if r not in self._logged:
                logger.info(r)
        self._logged = set(changed)

    def _read(self, rgb: np.ndarray, box: Tuple[int, int, int, int]) -> List[Symbol]:
        ox, oy, ex, ey = box
        image = Image.fromarray(rgb[oy:ey, ox:ex])
        if image.width * image.height > MAX_PIXELS:
            image.thumbnail((2000, 2000), Image.Resampling.LANCZOS)
        sx, sy = (ex - ox) / image.width, (ey - oy) / image.height  # Screen AI pixels -> screenshot pixels
        result = self.screen_ai.annotate(image)
        symbols = []
        for line in result.lines:
            lb = line.bounding_box
            for word in line.words:
                for s in word.symbols:
                    b = s.bounding_box
                    x0, y0, x1, y1 = ox + b.x * sx, oy + b.y * sy, ox + (b.x + b.width) * sx, oy + (b.y + b.height) * sy
                    symbols.append(Symbol(s.utf8_string, s.confidence, (x0 + x1) / 2, (y0 + y1) / 2,
                                          ox + (lb.x + lb.width / 2) * sx, oy + (lb.y + lb.height / 2) * sy,
                                          (x0, y0, x1, y1)))
        return symbols


def _around(crops: List[LineCrop], W: int, H: int) -> Tuple[int, int, int, int]:
    """The box around all unsure lines with some context: one Screen AI call costs ~100 ms whatever the size."""
    boxes = []
    for crop in crops:
        x0, y0, x1, y1 = crop.box
        pad = int(PAD * (x1 - x0 if crop.vertical else y1 - y0))
        boxes.append((x0 - pad, y0 - pad, x1 + pad, y1 + pad))
    return (max(0, min(b[0] for b in boxes)), max(0, min(b[1] for b in boxes)),
            min(W, max(b[2] for b in boxes)), min(H, max(b[3] for b in boxes)))


def _unsure(c: V.Char) -> bool:
    return c.conf < THRESHOLD and bool(KANA_KANJI.fullmatch(c.text))


def _merge(crop: LineCrop, chars: List[V.Char], symbols: List[Symbol]) -> List[str]:
    """Replace each unsure character by the Screen AI character of the same line nearest its cell's center,
    if more confident, or drop it where it sits on a neighbor's glyph by Screen AI; returns the changes as log lines."""
    x0, y0, x1, y1 = crop.box
    ours = sorted((s for s in symbols if (x0 <= s.line_x < x1 if crop.vertical else y0 <= s.line_y < y1)),
                  key=lambda s: s.y if crop.vertical else s.x)
    cells = cell_boxes(crop, [(c.x0, c.x1) for c in chars])
    hits = [_nearest(ours, cell) for cell in cells]
    before = "".join(c.text for c in chars)
    changed, extra = [], []
    for i, (c, hit) in enumerate(zip(chars, hits)):
        if not _unsure(c):
            continue
        if hit is None:
            # VOCR6 sometimes reads one glyph as two (梳 -> 梳流): drop a character that sits on a neighbor's glyph
            if (0 < i < len(chars) - 1 and None not in (hits[i - 1], hits[i + 1]) and hits[i + 1] == hits[i - 1] + 1
                    and any(_covers(ours[hits[j]].box, cells[i]) for j in (i - 1, i + 1))):
                changed.append(f"Screen AI: {c.text} ({c.conf:.2f}) -> nothing in {before}")
                extra.append(i)
            else:
                logger.debug(f"Screen AI: nothing at {c.text} ({c.conf:.2f}) in {before}")
            continue
        s = ours[hit]
        if s.text != c.text and s.conf > c.conf + MARGIN and KANA_KANJI.fullmatch(s.text):
            changed.append(f"Screen AI: {c.text} ({c.conf:.2f}) -> {s.text} ({s.conf:.2f}) in {before}")
            c.text, c.conf = s.text, s.conf
        else:
            logger.debug(f"Screen AI: kept {c.text} ({c.conf:.2f}) over {s.text} ({s.conf:.2f}) in {before}")
    for i in reversed(extra):
        middle = (chars[i].x0 + chars[i].x1) / 2  # its neighbors split its cell
        chars[i - 1].x1, chars[i + 1].x0 = middle, middle
        del chars[i]
    return changed


def _covers(box: Tuple[float, float, float, float], cell: Tuple[float, float, float, float]) -> bool:
    """Whether the box contains the cell's center."""
    mx, my = (cell[0] + cell[2]) / 2, (cell[1] + cell[3]) / 2
    return box[0] <= mx < box[2] and box[1] <= my < box[3]


def _nearest(ours: List[Symbol], cell: Tuple[float, float, float, float]) -> Optional[int]:
    """The index of the Screen AI character whose center is in the cell and nearest the cell's center, if any."""
    cx0, cy0, cx1, cy1 = cell
    mx, my = (cx0 + cx1) / 2, (cy0 + cy1) / 2
    inside = [i for i, s in enumerate(ours) if cx0 <= s.x < cx1 and cy0 <= s.y < cy1]
    return min(inside, key=lambda i: (ours[i].x - mx) ** 2 + (ours[i].y - my) ** 2, default=None)
