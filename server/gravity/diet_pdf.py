"""Branded A4 PDF for a generated diet plan, written without third-party libraries.

Text uses the built-in Helvetica fonts, so it is limited to Latin characters; the rupee
sign is written as "Rs." and other characters are transliterated or dropped.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping
import struct
import unicodedata
import zlib

from .diet_nutrition import DIET_LABELS, GOAL_LABELS, SLOT_LABELS


PAGE_W, PAGE_H = 595.0, 842.0
MARGIN = 40.0
IST = timezone(timedelta(hours=5, minutes=30))

_REGULAR = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
]
_BOLD = [
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
]
_REPLACEMENTS = {
    "₹": "Rs.", "–": "-", "—": "-", "‘": "'", "’": "'", "“": '"',
    "”": '"', "•": "-", "×": "x", "½": "1/2", "¼": "1/4", "¾": "3/4",
    "⅓": "1/3", "≈": "~", "≤": "<=", "≥": ">=", "°": " deg", "…": "...",
}


@dataclass(frozen=True)
class Brand:
    name: str
    phone: str
    accent: tuple[float, float, float]
    dark: tuple[float, float, float]
    logo_path: Path | None


def clean(text: object) -> str:
    value = str(text or "")
    for source, target in _REPLACEMENTS.items():
        value = value.replace(source, target)
    value = unicodedata.normalize("NFKD", value)
    return "".join(character for character in value if 32 <= ord(character) < 127)


def _width(text: str, size: float, bold: bool) -> float:
    table = _BOLD if bold else _REGULAR
    return sum(table[ord(character) - 32] for character in text) * size / 1000


def wrap(text: str, size: float, width: float, bold: bool = False) -> list[str]:
    lines: list[str] = []
    for paragraph in clean(text).split("\n"):
        current = ""
        for word in paragraph.split(" "):
            candidate = f"{current} {word}".strip()
            if _width(candidate, size, bold) <= width:
                current = candidate
                continue
            if current:
                lines.append(current)
            while _width(word, size, bold) > width and len(word) > 1:
                cut = len(word)
                while cut > 1 and _width(word[:cut], size, bold) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines or [""]


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _png(path: Path) -> tuple[int, int, bytes, bytes | None]:
    """Decode an 8-bit, non-interlaced RGB or RGBA PNG into raw RGB and alpha bytes."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Logo is not a PNG")
    position, idat, header = 8, b"", None
    while position < len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        chunk = data[position + 8:position + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", chunk)
        elif kind == b"IDAT":
            idat += chunk
        position += 12 + length
    if header is None:
        raise ValueError("Logo has no header")
    width, height, depth, colour, _, _, interlace = header
    if depth != 8 or colour not in (2, 6) or interlace:
        raise ValueError("Logo must be an 8-bit, non-interlaced RGB or RGBA PNG")
    channels = 3 if colour == 2 else 4
    stride = width * channels
    raw = zlib.decompress(idat)
    rows: list[bytearray] = []
    previous = bytearray(stride)
    for row_index in range(height):
        start = row_index * (stride + 1)
        kind = raw[start]
        row = bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride):
            left = row[i - channels] if i >= channels else 0
            up = previous[i]
            corner = previous[i - channels] if i >= channels else 0
            if kind == 1:
                row[i] = (row[i] + left) & 0xFF
            elif kind == 2:
                row[i] = (row[i] + up) & 0xFF
            elif kind == 3:
                row[i] = (row[i] + ((left + up) >> 1)) & 0xFF
            elif kind == 4:
                estimate = left + up - corner
                pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - corner)
                predictor = left if pa <= pb and pa <= pc else (up if pb <= pc else corner)
                row[i] = (row[i] + predictor) & 0xFF
        rows.append(row)
        previous = row
    pixels = b"".join(rows)
    if channels == 3:
        return width, height, pixels, None
    rgb = bytearray()
    alpha = bytearray()
    for index in range(0, len(pixels), 4):
        rgb += pixels[index:index + 3]
        alpha.append(pixels[index + 3])
    return width, height, bytes(rgb), bytes(alpha)


class _Document:
    def __init__(self, brand: Brand, footer: str) -> None:
        self.brand = brand
        self.footer = footer
        self.pages: list[list[str]] = []
        self.ops: list[str] = []
        self.y = 0.0
        self.logo = None
        if brand.logo_path is not None and brand.logo_path.is_file():
            try:
                self.logo = _png(brand.logo_path)
            except (ValueError, zlib.error, struct.error):
                self.logo = None

    def new_page(self) -> None:
        self.ops = []
        self.pages.append(self.ops)
        self.y = PAGE_H - MARGIN

    def colour(self, rgb: tuple[float, float, float], stroke: bool = False) -> None:
        self.ops.append(f"{rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} {'RG' if stroke else 'rg'}")

    def rect(self, x: float, y: float, w: float, h: float, rgb: tuple[float, float, float]) -> None:
        self.colour(rgb)
        self.ops.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")

    def line(self, x1: float, y1: float, x2: float, y2: float, rgb: tuple[float, float, float], width: float = 0.6) -> None:
        self.colour(rgb, stroke=True)
        self.ops.append(f"{width:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")

    def text(self, x: float, y: float, value: str, size: float, bold: bool = False,
             rgb: tuple[float, float, float] = (0.1, 0.1, 0.1), align: str = "left") -> None:
        content = clean(value)
        if align == "right":
            x -= _width(content, size, bold)
        self.colour(rgb)
        font = "F2" if bold else "F1"
        self.ops.append(f"BT /{font} {size:.1f} Tf {x:.2f} {y:.2f} Td ({_escape(content)}) Tj ET")

    def ensure(self, height: float) -> bool:
        if self.y - height < MARGIN + 30:
            self.new_page()
            return True
        return False

    def build(self) -> bytes:
        objects: list[bytes] = []

        def add(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        catalog = add(b"")
        pages_id = add(b"")
        regular = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        image_ref = ""
        if self.logo:
            width, height, rgb, alpha = self.logo
            mask_ref = ""
            if alpha is not None:
                packed = zlib.compress(alpha)
                mask = add(
                    f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace /DeviceGray "
                    f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(packed)} >>\nstream\n".encode("ascii")
                    + packed + b"\nendstream"
                )
                mask_ref = f" /SMask {mask} 0 R"
            packed = zlib.compress(rgb)
            image = add(
                f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace /DeviceRGB "
                f"/BitsPerComponent 8 /Filter /FlateDecode{mask_ref} /Length {len(packed)} >>\nstream\n".encode("ascii")
                + packed + b"\nendstream"
            )
            image_ref = f" /XObject << /Logo {image} 0 R >>"
        resources = f"<< /Font << /F1 {regular} 0 R /F2 {bold} 0 R >>{image_ref} >>"
        page_ids = []
        total = len(self.pages)
        for number, ops in enumerate(self.pages, start=1):
            footer = [
                f"0.6 0.6 0.6 RG 0.5 w {MARGIN:.2f} 34 m {PAGE_W - MARGIN:.2f} 34 l S",
                f"0.45 0.45 0.45 rg BT /F1 7.5 Tf {MARGIN:.2f} 22 Td ({_escape(clean(self.footer))}) Tj ET",
                f"0.45 0.45 0.45 rg BT /F1 7.5 Tf {PAGE_W - MARGIN - 40:.2f} 22 Td (Page {number} of {total}) Tj ET",
            ]
            stream = zlib.compress("\n".join(ops + footer).encode("latin-1"))
            content = add(f"<< /Length {len(stream)} /Filter /FlateDecode >>\nstream\n".encode("ascii") + stream + b"\nendstream")
            page_ids.append(add(
                f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {PAGE_W:.0f} {PAGE_H:.0f}] "
                f"/Resources {resources} /Contents {content} 0 R >>".encode("ascii")
            ))
        objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
        kids = " ".join(f"{page} 0 R" for page in page_ids)
        objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
        output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for index, body in enumerate(objects, start=1):
            offsets.append(len(output))
            output += f"{index} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
        xref = len(output)
        output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
        for offset in offsets:
            output += f"{offset:010d} 00000 n \n".encode("ascii")
        output += f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
        return bytes(output)


GREY = (0.42, 0.42, 0.42)
INK = (0.10, 0.10, 0.10)
RULE = (0.85, 0.85, 0.85)
SHADE = (0.96, 0.96, 0.96)
WHITE = (1.0, 1.0, 1.0)


def render_plan_pdf(
    *,
    brand: Brand,
    reference: str,
    buyer_name: str,
    generated_at: int,
    snapshot: Mapping[str, object],
    targets: Mapping[str, object],
    plan: Mapping[str, object],
) -> bytes:
    """Print-ready plan: analysis, every week with two options per meal, grocery lists and a tracker."""
    member = clean(buyer_name).strip() or "Member"
    doc = _Document(brand, f"{brand.name} - Diet plan {reference} for {member}. General guidance, not medical advice.")
    doc.new_page()
    content_w = PAGE_W - 2 * MARGIN
    weeks = list(plan.get("weeks") or [])  # type: ignore[arg-type]
    monthly = plan.get("kind") == "monthly"
    analysis = targets.get("analysis") if isinstance(targets.get("analysis"), Mapping) else {}

    def section(title: str, lines: list[str]) -> None:
        if not lines:
            return
        doc.ensure(40)
        doc.text(MARGIN, doc.y - 4, title, 11, bold=True, rgb=INK)
        doc.rect(MARGIN, doc.y - 10, 28, 2, doc.brand.accent)
        doc.y -= 22
        for entry in lines:
            wrapped = wrap(entry, 9.5, content_w - 12)
            doc.ensure(len(wrapped) * 12.5 + 4)
            doc.text(MARGIN, doc.y, "-", 9.5, bold=True, rgb=doc.brand.accent)
            for line in wrapped:
                doc.text(MARGIN + 12, doc.y, line, 9.5, rgb=INK)
                doc.y -= 12.5
            doc.y -= 3
        doc.y -= 10

    band = 78.0
    doc.rect(0, PAGE_H - band, PAGE_W, band, brand.dark)
    doc.rect(0, PAGE_H - band - 4, PAGE_W, 4, brand.accent)
    text_x = MARGIN
    if doc.logo:
        doc.ops.append(f"q 50 0 0 50 {MARGIN:.2f} {PAGE_H - band + 14:.2f} cm /Logo Do Q")
        text_x = MARGIN + 62
    doc.text(text_x, PAGE_H - 40, brand.name.upper(), 18, bold=True, rgb=WHITE)
    title = "PERSONALISED 4-WEEK DIET PLAN" if monthly else "PERSONALISED 7-DAY DIET PLAN"
    doc.text(text_x, PAGE_H - 58, title, 9.5, bold=True, rgb=brand.accent)
    stamp = datetime.fromtimestamp(generated_at, IST).strftime("%d %b %Y")
    doc.text(PAGE_W - MARGIN, PAGE_H - 40, f"Ref {reference}", 9, bold=True, rgb=WHITE, align="right")
    doc.text(PAGE_W - MARGIN, PAGE_H - 55, f"Generated {stamp}", 8.5, rgb=(0.8, 0.8, 0.8), align="right")
    doc.y = PAGE_H - band - 30

    details = [
        ("Member", member),
        ("Plan", "Monthly (4 weeks)" if monthly else "Weekly (7 days)"),
        ("Goal", GOAL_LABELS.get(str(snapshot.get("goal")), "")),
        ("Diet", DIET_LABELS.get(str(snapshot.get("dietType")), "")),
    ]
    column = content_w / 4
    for index, (label, value) in enumerate(details):
        x = MARGIN + index * column
        doc.text(x, doc.y, label.upper(), 7.5, bold=True, rgb=GREY)
        doc.text(x, doc.y - 14, wrap(value, 11, column - 8, bold=True)[0], 11, bold=True, rgb=INK)
    doc.y -= 40

    first = weeks[0].get("targets") if weeks and isinstance(weeks[0].get("targets"), Mapping) else targets
    stats = [
        ("Calories", f"{first['calories']} kcal"),
        ("Protein", f"{first['proteinG']} g"),
        ("Carbs", f"{first['carbsG']} g"),
        ("Fat", f"{first['fatG']} g"),
        ("Fibre", f"{first['fibreG']} g"),
        ("Water", f"{first['waterLitres']} L"),
    ]
    box_w = (content_w - 5 * 6) / 6
    for index, (label, value) in enumerate(stats):
        x = MARGIN + index * (box_w + 6)
        doc.rect(x, doc.y - 40, box_w, 44, SHADE)
        doc.rect(x, doc.y + 2, box_w, 2, brand.accent)
        doc.text(x + 7, doc.y - 12, label.upper(), 7, bold=True, rgb=GREY)
        doc.text(x + 7, doc.y - 30, value, 11.5, bold=True, rgb=INK)
    doc.y -= 56

    # ---- Your analysis -------------------------------------------------------------------
    facts: list[tuple[str, str]] = []
    if analysis.get("bmi") is not None:
        facts.append(("BMI", f"{analysis['bmi']} ({analysis.get('bmiBand', '')})"))
    facts.append(("Resting burn (BMR)", f"{targets.get('bmr')} kcal"))
    facts.append(("Maintenance", f"about {targets.get('maintenanceCalories')} kcal"))
    if analysis.get("hasBca"):
        facts.append(("Body fat", f"{analysis.get('bodyFatPercent')}% ({analysis.get('bodyFatBand', '')})"))
        facts.append(("Fat mass / lean mass", f"{analysis.get('fatMassKg')} kg / {analysis.get('fatFreeMassKg')} kg"))
        if analysis.get("skeletalMuscleKg") is not None:
            facts.append(("Skeletal muscle", f"{analysis['skeletalMuscleKg']} kg"))
        if analysis.get("visceralFatGrade") is not None:
            label = "high, needs attention" if analysis.get("visceralFatHigh") else "in the standard range"
            facts.append(("Visceral fat", f"grade {float(analysis['visceralFatGrade']):g} ({label})"))
        if float(analysis.get("fatToLoseKg") or 0) > 0:  # type: ignore[arg-type]
            facts.append(("Fat to lose for a healthy level", f"about {analysis['fatToLoseKg']} kg"))
    if analysis.get("weeksToTarget"):
        facts.append(("Time to your target weight", f"about {analysis['weeksToTarget']} weeks at a safe pace"))
    rows = (len(facts) + 1) // 2
    height = 30 + rows * 15 + 8
    doc.ensure(height + 40)
    doc.rect(MARGIN, doc.y - height, content_w, height, SHADE)
    doc.rect(MARGIN, doc.y - height, 3, height, brand.accent)
    heading = "YOUR BODY ANALYSIS" + (" (FROM YOUR BCA REPORT)" if analysis.get("hasBca") else "")
    doc.text(MARGIN + 12, doc.y - 16, heading, 8.5, bold=True, rgb=INK)
    half = (content_w - 24) / 2
    for index, (label, value) in enumerate(facts):
        x = MARGIN + 12 + (index % 2) * half
        y = doc.y - 34 - (index // 2) * 15
        doc.text(x, y, f"{label}:", 8.5, rgb=GREY)
        doc.text(x + _width(f"{label}: ", 8.5, False), y, value, 8.5, bold=True, rgb=INK)
    doc.y -= height + 10
    method = (
        f"Targets are calculated with {targets.get('method')}: maintenance is about {targets.get('maintenanceCalories')} kcal, "
        f"and your plan is set {targets.get('adjustment')}. Meal calories and costs are estimates."
    )
    if monthly:
        method += " Weeks 3 and 4 are recalculated for the weight you should reach by then."
    for line in wrap(method, 8.5, content_w):
        doc.text(MARGIN, doc.y, line, 8.5, rgb=GREY)
        doc.y -= 11
    doc.y -= 6
    for line in wrap(str(plan.get("summary", "")), 10.5, content_w):
        doc.text(MARGIN, doc.y, line, 10.5, rgb=INK)
        doc.y -= 14
    doc.y -= 8

    # ---- Weeks ----------------------------------------------------------------------------
    columns = (("Meal", 70.0), ("Option A", (content_w - 70) / 2), ("Option B (choose instead)", (content_w - 70) / 2))

    def table_header() -> None:
        doc.rect(MARGIN, doc.y - 16, content_w, 18, brand.dark)
        x = MARGIN
        for name, width in columns:
            doc.text(x + 5, doc.y - 10, name.upper(), 7.5, bold=True, rgb=WHITE)
            x += width
        doc.y -= 18

    def option_lines(option: Mapping[str, object], width: float) -> list[tuple[str, bool, bool]]:
        lines = [(line, True, False) for line in wrap(str(option["title"]), 8.5, width - 10, bold=True)]
        for item in option["items"]:  # type: ignore[union-attr]
            lines += [(line, False, False) for line in wrap(f"- {item['food']}: {item['quantity']}", 8.5, width - 10)]  # type: ignore[index]
        lines.append((f"about {option['kcal']} kcal, {option['proteinG']} g protein", False, True))
        return lines

    for week in weeks:
        if monthly:
            theme_lines = wrap(str(week.get("theme") or ""), 8.5, content_w - 20)[:3] if week.get("theme") else []
            band_h = 22 + 11 * len(theme_lines)
            doc.ensure(band_h + 70)
            doc.rect(MARGIN, doc.y - band_h, content_w, band_h + 2, brand.dark)
            doc.text(MARGIN + 10, doc.y - 13, f"WEEK {week['week']}", 12, bold=True, rgb=brand.accent)
            week_targets = week.get("targets") if isinstance(week.get("targets"), Mapping) else None
            if week_targets:
                doc.text(PAGE_W - MARGIN - 10, doc.y - 13, f"{week_targets['calories']} kcal  |  {week_targets['proteinG']} g protein a day", 9, bold=True, rgb=WHITE, align="right")
            for index, line in enumerate(theme_lines):
                doc.text(MARGIN + 10, doc.y - 25 - index * 11, line, 8.5, rgb=(0.85, 0.85, 0.85))
            doc.y -= band_h + 12
        elif week.get("theme"):
            for line in wrap(str(week["theme"]), 9.5, content_w):
                doc.text(MARGIN, doc.y, line, 9.5, bold=True, rgb=INK)
                doc.y -= 13
            doc.y -= 4
        for day in week.get("days", []):  # type: ignore[union-attr]
            cost = f"  |  about Rs.{day['approxCostInr']}" if day.get("approxCostInr") else ""
            heading = f"{day['day']}  |  about {day['totalKcal']} kcal, {day['totalProteinG']} g protein{cost}"
            doc.ensure(80)
            doc.text(MARGIN, doc.y - 4, (f"Week {week['week']}, " if monthly else "") + heading, 11, bold=True, rgb=INK)
            doc.rect(MARGIN, doc.y - 10, 28, 2, brand.accent)
            doc.y -= 18
            table_header()
            for row_index, meal in enumerate(day["meals"]):
                options = meal["options"]
                cell_a = option_lines(options[0], columns[1][1])
                if len(options) > 1:
                    cell_b = option_lines(options[1], columns[2][1])
                elif meal.get("swap"):
                    cell_b = [(line, False, True) for line in wrap(f"Easy swap: {meal['swap']}", 8, columns[2][1] - 10)]
                else:
                    cell_b = [("-", False, True)]
                label = [(line, True, False) for line in wrap(SLOT_LABELS.get(str(meal["slot"]), ""), 8.5, columns[0][1] - 10, bold=True)]
                cells = [label, cell_a, cell_b]
                height = max(len(cell) for cell in cells) * 11 + 8
                if doc.ensure(height):
                    table_header()
                if row_index % 2:
                    doc.rect(MARGIN, doc.y - height, content_w, height, SHADE)
                x = MARGIN
                for cell, (_, width) in zip(cells, columns):
                    for line_index, (line, bold, muted) in enumerate(cell):
                        doc.text(x + 5, doc.y - 11 - line_index * 11, line, 8 if muted else 8.5, bold=bold, rgb=GREY if muted else INK)
                    x += width
                doc.y -= height
                doc.line(MARGIN, doc.y, MARGIN + content_w, doc.y, RULE)
            doc.y -= 16

        groceries = week.get("groceryList") or []
        if groceries:
            half_w = (content_w - 16) / 2
            entries: list[tuple[str, bool]] = []
            for group in groceries:  # type: ignore[union-attr]
                entries.append((str(group["category"]).upper(), True))
                entries += [(f"[  ] {item['item']}: {item['quantity']}", False) for item in group["items"]]
            # Keep the heading with at least a few rows; then flow the list in two columns across pages.
            doc.ensure(min(40 + ((len(entries) + 1) // 2) * 12, 140))
            label = f"Week {week['week']} grocery list" if monthly else "Grocery list for the week"
            cost = f"  (food for the week costs about Rs.{week['approxWeekCostInr']})" if week.get("approxWeekCostInr") else ""
            doc.text(MARGIN, doc.y - 4, label + cost, 11, bold=True, rgb=INK)
            doc.rect(MARGIN, doc.y - 10, 28, 2, brand.accent)
            doc.y -= 24
            while entries:
                rows = max(1, int((doc.y - (MARGIN + 34)) // 12))
                chunk, entries = entries[:rows * 2], entries[rows * 2:]
                per_column = (len(chunk) + 1) // 2
                for column_index, column_entries in enumerate((chunk[:per_column], chunk[per_column:])):
                    x = MARGIN + column_index * (half_w + 16)
                    for line_index, (text, header) in enumerate(column_entries):
                        doc.text(x, doc.y - line_index * 12, wrap(text, 8.5, half_w)[0], 7.5 if header else 8.5, bold=header, rgb=GREY if header else INK)
                doc.y -= per_column * 12 + 4
                if entries:
                    doc.new_page()
            doc.y -= 8
        prep = list(week.get("prepTips") or [])  # type: ignore[arg-type]
        if prep:
            section(f"Week {week['week']} meal prep" if monthly else "Meal prep for the week", prep)

    section("Food swaps", [f"Instead of {item['insteadOf']}: {item['use']}" for item in plan.get("substitutions", [])])  # type: ignore[union-attr]
    hydration = [f"Aim for about {first['waterLitres']} litres of water a day, more on hot days and training days."]
    section("Hydration", hydration + list(plan.get("hydrationTips", [])))  # type: ignore[arg-type]
    section("Eating out, weddings and festivals", list(plan.get("eatingOut", [])))  # type: ignore[arg-type]
    section("Tips", list(plan.get("notes", [])))  # type: ignore[arg-type]

    # ---- Check-in tracker ----------------------------------------------------------------
    rows_needed = (len(weeks) if monthly else 1) + 1
    tracker_columns = (("Check-in", 90.0), ("Date", 90.0), ("Weight (kg)", 90.0), ("Waist (cm)", 90.0), ("How I feel", content_w - 360))
    doc.ensure(40 + rows_needed * 22)
    doc.text(MARGIN, doc.y - 4, "Your weekly check-in", 11, bold=True, rgb=INK)
    doc.rect(MARGIN, doc.y - 10, 28, 2, brand.accent)
    doc.y -= 20
    doc.rect(MARGIN, doc.y - 16, content_w, 18, brand.dark)
    x = MARGIN
    for name, width in tracker_columns:
        doc.text(x + 5, doc.y - 10, name.upper(), 7.5, bold=True, rgb=WHITE)
        x += width
    doc.y -= 18
    for row_index in range(rows_needed):
        label = "Start" if row_index == 0 else f"End of week {row_index}"
        if row_index % 2:
            doc.rect(MARGIN, doc.y - 22, content_w, 22, SHADE)
        doc.text(MARGIN + 5, doc.y - 14, label, 8.5, bold=True, rgb=INK)
        doc.y -= 22
        doc.line(MARGIN, doc.y, MARGIN + content_w, doc.y, RULE)
    doc.y -= 16
    for line in wrap("Weigh yourself on the same day each week, in the morning before food. Repeat your BCA test after 4 weeks to see fat lost and muscle kept.", 8.5, content_w):
        doc.text(MARGIN, doc.y, line, 8.5, rgb=GREY)
        doc.y -= 11
    doc.y -= 12

    disclaimer = (
        "This plan is general fitness nutrition guidance generated with the help of AI from the details you "
        "entered. It is not medical advice, a diagnosis or a treatment plan, and results are not guaranteed. "
        "Calorie, protein and cost figures are estimates. Check food labels for allergens. If you have a medical "
        "condition, are pregnant or breastfeeding, take regular medication, or feel unwell while following this "
        f"plan, stop and consult a qualified doctor or registered dietitian. Questions: {brand.name}"
        + (f", {brand.phone}." if brand.phone else ".")
    )
    lines = wrap(disclaimer, 8.5, content_w - 20)
    height = len(lines) * 11 + 26
    doc.ensure(height)
    doc.rect(MARGIN, doc.y - height, content_w, height, SHADE)
    doc.rect(MARGIN, doc.y - height, 3, height, brand.accent)
    doc.text(MARGIN + 12, doc.y - 14, "HEALTH NOTE", 8, bold=True, rgb=INK)
    for index, line in enumerate(lines):
        doc.text(MARGIN + 12, doc.y - 28 - index * 11, line, 8.5, rgb=GREY)
    doc.y -= height
    return doc.build()
