"""A graphic has the words on it already, so nothing is written over it twice."""

from salience.studio.contracts import GraphicWords
from salience.studio.edit.captions import Cue
from salience.studio.lettering import Graphic, not_said_twice

WORDS = GraphicWords(text="Prices rose by 12% in May, and “nobody” knew why.", source="According to CIO in May 2026")


def test_what_stands_on_a_graphic_is_not_written_over_it_again() -> None:
    captions = (
        Cue(0, 1500, "According to CIO in May 2026:\nprices rose by 12%"),
        Cue(1500, 3000, "in May, and “nobody” knew why."),
        Cue(3000, 4500, "Then they fell."),
    )
    assert not_said_twice(captions, [Graphic("a", 0, 3000, WORDS)]) == captions[2:]


def test_other_words_stay_and_so_do_parts_of_words() -> None:
    captions = (Cue(0, 1000, "Something else."), Cue(1000, 2000, "rose by 1"))
    assert not_said_twice(captions, [Graphic("a", 0, 3000, WORDS)]) == captions


def test_over_a_cut_only_the_part_beside_the_graphic_stays() -> None:
    cue = Cue(1000, 3000, "prices rose by 12%")
    assert not_said_twice([cue], [Graphic("a", 2000, 5000, WORDS)]) == (Cue(1000, 2000, cue.text),)
    assert not_said_twice([cue], [Graphic("a", 0, 2000, WORDS)]) == (Cue(2000, 3000, cue.text),)
    assert not_said_twice([cue], [Graphic("a", 1200, 5000, WORDS)]) == ()


def test_with_no_graphic_every_caption_stays() -> None:
    captions = (Cue(0, 1000, "prices rose by 12%"),)
    assert not_said_twice(captions, []) == captions
