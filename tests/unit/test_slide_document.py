"""Slides as a PDF: every picture whole on a page of its own, by plain code and the same each time."""

from __future__ import annotations

import re

import pytest

from salience.posting.places.slide_document import document_of
from tests.support.places import JPEG


def test_each_picture_is_a_page_and_every_part_is_where_the_table_says() -> None:
    made = document_of([JPEG, JPEG + b"another"])
    assert made.startswith(b"%PDF-1.4") and made.endswith(b"%%EOF\n") and made == document_of([JPEG, JPEG + b"another"])
    assert b"/Count 2" in made and made.count(b"/Subtype /Image") == 2 and made.count(b"/Width 1 /Height 1") == 2
    assert made.count(b"/DeviceGray") == 2  # as the header of this very file says
    start = int(re.findall(rb"startxref\n(\d+)\n", made)[0])
    table = made[start:].split(b"\n")
    count = int(table[1].split()[1])
    for number, entry in enumerate(table[3 : 2 + count], 1):
        assert len(entry) == 19 and made[int(entry[:10]) :].startswith(f"{number} 0 obj".encode())


def test_what_is_no_jpeg_makes_no_document() -> None:
    for content in (b"", b"no picture", JPEG[:30]):
        with pytest.raises(ValueError, match="not a JPEG"):
            document_of([content])
