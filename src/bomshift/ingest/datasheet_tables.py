"""Recover damaged PDF table cells. Never use OCR to replace legible numeric columns."""
from dataclasses import dataclass
from functools import lru_cache
import math
import re
import unicodedata


_TEMP = "Operation Temperature Range"
_LINEUP = re.compile(r"(?m)^(\d+ +)([A-Z]{2,}\d[A-Z0-9-]{6,}) +(\d+(?:\.\d+)?)([^\s\w]|[^\x00-\x7f])(?= +\d)")
_L_ROW = re.compile(r"(?m)^\d+(?:\.\d+)?\s+±\d+%")


def _repair_units(text, layer):
    """Use PDFium's CID maps only if the same visual row agrees on model and digits."""
    def repair(match):
        model, number = match[2], match[3]
        hit = layer.search(model).get_next()
        if hit:
            _, bottom, _, top = layer.get_charbox(hit[0])
            row = unicodedata.normalize("NFKC", layer.get_text_bounded(bottom=bottom, top=top))
            unit = re.search(rf"\b{model}\s+{re.escape(number)}([pnμu]F)\b", row)
            if unit:
                return match[0][:-1] + unit[1]
        return match[0]

    return _LINEUP.sub(repair, text)


@dataclass(frozen=True)
class Cell:
    x: float
    y: float
    width: float
    height: float
    text: str

    def aligned(self, other):
        return abs(self.y - other.y) < min(self.height, other.height) / 2


@lru_cache(maxsize=1)
def _engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1)


def _read_cells(page, layer, label):
    """Locate the table by an intact heading, in PDF points, before rasterizing."""
    hit = layer.search(label).get_next()
    if not hit:
        return []
    _, low, _, high = layer.get_charbox(hit[0])
    height = page.get_height()
    if label == _TEMP:
        # Include adjacent class tables and leave context around the grid.
        bottom, top = low - 30 * (high - low), min(height, high + 160)
    else:
        bottom, top = math.floor(low) - 19, math.ceil(high) + 33
    crop = (0, max(bottom, 0), 0, max(height - top, 0))
    scale = min(3, 2400 / max(page.get_width(), height - crop[1] - crop[3]))
    bitmap = page.render(scale=scale, crop=crop)
    try:
        result, _ = _engine()(bitmap.to_numpy(), use_cls=False)
    finally:
        bitmap.close()
    cells = []
    for box, text, confidence in result or []:
        if confidence < (0.70 if text in ("(Ω)", "(mΩ)") else 0.85):
            continue
        (x, top), _, (right, bottom), _ = box
        text = re.sub(r"°?℃C?", "°C", text.strip())
        cells.append(Cell(x, (top + bottom) / 2, right - x, bottom - top, text))
    return sorted(cells, key=lambda c: c.x)


def temperature_rows(cells):
    # Locate both columns independently. Capacitance change is another signed
    # interval immediately to the right and must never be taken for temperature.
    headings = sorted((c for c in cells if _TEMP in c.text and re.search("°C|℃", c.text)), key=lambda c: c.y)
    for i, heading in enumerate(headings):
        end = headings[i+1].y if i+1 < len(headings) else heading.y + 10 * heading.height
        codes = [c for c in cells if heading.aligned(c) and c.text == "EIA Code" and c.x < heading.x]
        if len(codes) != 1:
            continue
        for code in cells:
            if not (codes[0].x <= code.x < codes[0].x + codes[0].width
                    and heading.y < code.y < end
                    and re.fullmatch(r"[A-Z]\d[A-Z]", code.text)):
                continue
            ranges = [c.text for c in cells if code.aligned(c) and heading.x <= c.x < heading.x + heading.width
                      and re.fullmatch(r"[-+−]?\d+\s*[~～]\s*[+-]?\d+", c.text)]
            if len(ranges) == 1:
                yield f"[OCR] {codes[0].text} {heading.text}\n{code.text} {ranges[0]}"


def inductor_header(cells):
    """Join the stacked labels, units and limits by their left edges."""
    first = [c for c in cells if re.fullmatch(r"\([μu]H\)", c.text)]
    if len(first) != 1:
        return ""
    start = first[0]
    columns = []
    for cell in cells:
        if not start.aligned(cell):
            continue
        if re.fullmatch(r"(?:min|typ|max)\.?(?:\s+(?:min|typ|max)\.?)*", cell.text, re.I):
            columns.extend(cell.text.split())
            continue
        stacked = [c for c in cells if abs(c.x - cell.x) < cell.height / 2]
        labels = [c.text for c in stacked if 0 < cell.y - c.y < 4 * cell.height
                  and c.text in ("直流电阻", "额定电流", "电流", "频率", "产品厚度")]
        limits = [c.text for c in stacked if 0 < c.y - cell.y < 1.5 * cell.height
                  and re.fullmatch(r"(?:min|typ|max)\.?", c.text, re.I)]
        columns.append(" ".join([*labels, cell.text, *limits]))
    if not any(c.text.rstrip("*") == "型号" and c.x > start.x for c in cells):
        return ""
    return "[OCR] " + " | ".join([*columns, "型号"])


def recover_tables(raw, pages):
    """Augment only suspect text-layer pages, preserving original page numbering."""
    try:
        import pypdfium2
    except ImportError:
        return pages
    pdf = None
    try:
        for index, text in enumerate(pages):
            lineup = "Capacitance Voltage Tolerance" in text and _LINEUP.search(text)
            temp = _TEMP in text and re.search(r"[\x01-\x08]", text)
            inductance = "(μH)" in text and "(MHz)" in text and "/g" in text and _L_ROW.search(text)
            if not (lineup or temp or inductance):
                continue
            if pdf is None:
                pdf = pypdfium2.PdfDocument(raw)
            page = pdf[index]
            try:
                layer = page.get_textpage()
                if lineup:
                    pages[index] = _repair_units(text, layer)
                if temp or inductance:
                    cells = _read_cells(page, layer, _TEMP if temp else "(MHz)")
                    if temp:
                        pages[index] = "\n".join([text, *temperature_rows(cells)])
                    elif header := inductor_header(cells):
                        pages[index] = text[:inductance.start()] + header + "\n" + text[inductance.start():]
            finally:
                page.close()
    finally:
        if pdf is not None:
            pdf.close()
    return pages
