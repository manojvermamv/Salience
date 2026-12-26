"""Slides as one PDF document, for places that show a document page by page.

A PDF can hold a JPEG file as it is. So nothing is drawn or packed anew, and it takes no program and no library.
"""

from __future__ import annotations

from collections.abc import Sequence

from salience.studio.slides import HEIGHT, WIDTH

_PAGE = f"{WIDTH // 2} {HEIGHT // 2}"  # points of 1/72 inch
_COLOURS = {1: "DeviceGray", 3: "DeviceRGB"}


def document_of(pictures: Sequence[bytes]) -> bytes:
    """A document with one page for each JPEG file, which it fills. Raises ValueError for one that is none."""
    pages = " ".join(f"{3 + 3 * at} 0 R" for at in range(len(pictures)))
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{pages}] /Count {len(pictures)} >>".encode()]
    wide, high = _PAGE.split()
    for at, picture in enumerate(pictures):
        page = 3 + 3 * at
        width, height, colours = _frame_of(picture)
        shown = f"q {wide} 0 0 {high} 0 0 cm /Slide Do Q".encode()
        about = (
            f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace /{_COLOURS[colours]} "
            f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(picture)} >>"
        )
        parts += [
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE}] /Contents {page + 1} 0 R "
            f"/Resources << /XObject << /Slide {page + 2} 0 R >> >> >>".encode(),
            b"<< /Length %d >>\nstream\n%b\nendstream" % (len(shown), shown),
            b"%b\nstream\n%b\nendstream" % (about.encode(), picture),
        ]
    made, begins = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for number, part in enumerate(parts, 1):
        begins.append(len(made))
        made += b"%d 0 obj\n%b\nendobj\n" % (number, part)
    table = "".join(f"{begin:010} 00000 n \n" for begin in begins)
    end = f"xref\n0 {len(parts) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(parts) + 1} /Root 1 0 R >>\n"
    return bytes(made) + f"{end}startxref\n{len(made)}\n%%EOF\n".encode()


def _frame_of(picture: bytes) -> tuple[int, int, int]:
    """How wide and high a JPEG file is, and of how many colours, from the part of its header that says so."""
    at = 2 if picture.startswith(b"\xff\xd8") else len(picture)
    while at + 10 <= len(picture) and picture[at] == 0xFF:
        kind, length = picture[at + 1], int.from_bytes(picture[at + 2 : at + 4])
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            height, width = int.from_bytes(picture[at + 5 : at + 7]), int.from_bytes(picture[at + 7 : at + 9])
            if picture[at + 9] in _COLOURS and width and height:
                return width, height, picture[at + 9]
            break
        at += 2 + length
    raise ValueError("this is not a JPEG picture that a document can hold")
