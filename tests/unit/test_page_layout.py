"""Which words of a page belong together. Words that were not one sentence there must never become one."""

from __future__ import annotations

import pytest

from salience.research.articles import main_text
from salience.research.proof import sentences, stands_alone

BODY = "".join(
    f"<p>Acme Corp said on Monday that plant number {number} would build more chips for phones and cars.</p>"
    for number in range(8)
)
CLAIM = "Nvidia sold banned chips to buyers in China last year."


def after_body(html: str) -> list[str]:
    """What is read of the piece of page after an ordinary text."""
    text, _ = main_text(f"<html><body><article>{BODY}{html}</article></body></html>".encode(), "text/html; charset=utf-8")
    assert text.startswith("Acme Corp said")
    return text.split("\n\n")[8:]


@pytest.mark.parametrize(
    "inside",
    [
        "<svg viewBox='0 0 2 2'><title>Link</title><path d='M1 1'/><g><circle/></g></svg>",
        "<script>var a = 1;</script>", "<style>p {}</style>", "<noscript><img src=a></noscript>", "<img src=a.png>",
        "<picture><source srcset=a><img src=a></picture>", "<template><p>Not shown.</p></template>", "<iframe src=a></iframe>",
        "<video><source src=a></video>", "<canvas></canvas>", "<wbr>", "<nobr></nobr>", "<!-- a -->", "<x-icon></x-icon>",
        "<span class='sr-only'>(opens in a new window)</span>", "<span aria-hidden='true'>→</span>", "<i class='icon'></i>",
    ],
)  # fmt: skip
def test_a_picture_an_icon_or_a_script_leaves_the_sentence_whole(inside: str) -> None:
    paragraph = f"<p>The government says there is no truth in <a href='https://x.example/r'>the report{inside}</a> {CLAIM}</p>"
    assert after_body(paragraph) == [f"The government says there is no truth in the report {CLAIM}"]


@pytest.mark.parametrize(
    "html",
    [
        "<p>It is not true that <aside>Ad</aside> {}</p>",
        "<p>It is not true that <div class=ad>Advertisement</div> {}</p>",
        "<p>It is not true that <div hidden>Advertisement</div> {}</p>",
        "<p>It is not true that <ul><li>Share</li></ul> {}</p>",
        "<div>It is not true that<div class=ad>Advertisement</div>{}</div>",
        "<div>It is not true that<h3>Read on</h3>{}</div>",
        "<div>It is not true that<iframe src=a></iframe>{}</div>",
        "<p>It is not true that<br>{}</p>",
        "<p>It is not true<br>{}</p>",
        "<p>These claims are false:<br>{}</p>",
        "<div>It is not true that<br> {}</div>",
        # Parted as if they were paragraphs, but the first cannot end there.
        "<p>It is not true that</p><p>{}</p>",
        "<p>Nobody believes, he said,</p><p>{}</p>",
        "<p>Falsch ist, dass</p><p>{}</p>",
        "<p>It is not true that<br><br>{}</p>",
        "<p>It is not true that</p>{}",
        "It is not true that<p>{}</p>",
        "<div><p>It is not true that</p></div><div><p>{}</p></div>",
        "<p>It is false that Maj. Gen.<br>{}</p>",
        "<p>It is false that he works for Beta Inc.<br>{}</p>",
        # A page's own elements can be lines or parts of one.
        "<x-title>It is not true</x-title><x-text>{}</x-text>",
        "<div><span>It is not true</span><span>{}</span></div>",
        "<div><span>It is not true</span> <span>{}</span></div>",
        "<div><strong>It is not true</strong>\n<a href=x>Read on</a>\n<em>{}</em></div>",
        # Words that are seen but not known, or that may not be seen.
        "<p>It is <em aria-hidden=true>not</em> true that {}</p>",
        "<p>The formula <math><mi>x</mi></math> shows that {}</p>",
    ],
)
def test_what_may_be_the_second_half_of_a_sentence_is_left_out(html: str) -> None:
    left = after_body(html.format(CLAIM))
    assert not any(CLAIM in part for part in left), left


def test_only_the_doubtful_sentence_is_left_out() -> None:
    more = "The company denied it. Nobody was fined for the sale."
    assert after_body(f"<p>About the case<br>{CLAIM} {more}</p>") == [more]
    assert after_body(f"<div>It is not true that<div>Ad</div>{CLAIM} {more}</div><p>{CLAIM}</p>") == [more, CLAIM]


@pytest.mark.parametrize(
    "html",
    [
        f"<p>Acme won the case.<br>{CLAIM}</p>",
        f"<p>Acme won the case.<br><br>{CLAIM}</p>",
        f"<div>Acme won the case.<div class=ad>Advertisement</div>{CLAIM}</div>",
        f"<p>Acme won the case.</p>{CLAIM}",
    ],
)
def test_a_whole_sentence_after_a_whole_sentence_is_read(html: str) -> None:
    assert after_body(html) == ["Acme won the case.", CLAIM]


def test_lines_are_not_joined_into_a_sentence_that_is_not_on_the_page() -> None:
    parts = after_body(
        "<p>Apple won the case<br>Samsung must pay 5 million dollars by Friday.</p>"
        "<p><strong>About Cure SMA</strong><br>Cure SMA is the leading organization in its country. It has 36 offices.</p>"
        "<h2>What now</h2><p>The judges meet again in May.</p>"
    )
    assert parts == ["It has 36 offices.", "The judges meet again in May."]


def test_a_part_right_after_a_full_stop_is_a_line_of_its_own() -> None:
    assert after_body(f"<p>The plant is the result of research.<span>{CLAIM}</span></p>") == [
        "The plant is the result of research.", CLAIM,
    ]  # fmt: skip
    # The stop may belong to a short form.
    assert after_body("<p>It is false that the U.S.<b>Senate has banned the chips of Acme.</b></p>") == []


@pytest.mark.parametrize("short", ["the U.S.", "Beta Inc.", "Maj. Gen."])
def test_the_first_half_before_a_break_after_a_short_form_is_left_out_too(short: str) -> None:
    for html in ("<p>Nobody knew of the plan of {}<br>Senate offices were closed in May.</p>", "<div>Nobody knew of the plan of {}<div>Ad</div>Senate</div>"):
        assert after_body(html.format(short)) == []
    # At the end of a paragraph it can end the sentence.
    assert after_body(f"<p>Nobody knew of the plan of the U.S.</p><p>{CLAIM}</p>") == [
        "Nobody knew of the plan of the U.S.", CLAIM,
    ]  # fmt: skip


def test_marked_words_in_a_sentence_stay_in_it() -> None:
    whole = "Acme Corp sold Beta Ltd to Ana Ruiz in May."
    assert after_body("<p>Acme <b>Corp</b> sold <i>Beta</i> <b>Ltd</b> to <a href=x>Ana</a> <a href=y>Ruiz</a> in May.</p>") == [whole]
    assert after_body("<div>Acme <b>Corp</b> sold <i>Beta</i> Ltd to <a href=x>Ana Ruiz</a> in May.</div>") == [whole]


def test_a_heading_before_a_paragraph_does_not_make_it_doubtful() -> None:
    assert after_body(f"<h2>What is true</h2><p>{CLAIM}</p>") == [CLAIM]
    assert after_body(f"<p><b>Key points</b></p><p>{CLAIM}</p>") == [CLAIM]
    assert after_body(f"<div><h3>Key points</h3>{CLAIM}</div>") == [CLAIM]


@pytest.mark.parametrize(
    "label",
    ["Published 22 Dec 2026, 11:09 PM IST", "Image: © yujie/Stock.adobe.com", "THE LATEST ON THE", "Log in", "By Jo Doe"],
)
def test_a_label_before_a_paragraph_does_not_make_it_doubtful(label: str) -> None:
    assert after_body(f"<p>{label}</p><p>{CLAIM}</p>") == [CLAIM]


def test_a_line_makes_only_what_stands_next_to_it_doubtful() -> None:
    assert after_body(f"<div class=top><span>World, business, and</span></div><div><p>{CLAIM}</p></div>") == [CLAIM]
    assert after_body(f"<p>It is the end of</p><h2>What now</h2><p>{CLAIM}</p>") == [CLAIM]


def test_an_icon_between_two_words_does_not_join_them() -> None:
    link = "<a href=x>a statement<svg><path/></svg></a>"
    assert after_body(f"<p>Acme said in {link}that it sold chips in May. It has 3<svg></svg>.</p>") == [
        "Acme said in a statement that it sold chips in May. It has 3."
    ]


def test_the_two_forms_of_a_number_leave_the_sentence_out() -> None:
    # One for the eye and one for a screen reader: which words are the sentence's cannot be known.
    shares = "Shares fell <span aria-hidden=true>5%</span><span class=sr-only>5 percent</span> on Monday in New York."
    assert after_body(f"<p>{shares}</p><p>{CLAIM}</p>") == [CLAIM]


def test_a_sentence_that_is_mostly_a_link_is_read_when_words_stand_on_both_sides() -> None:
    link = "<a href=x>Multilateral Alignment of Technology Control on Hardware (Match)</a>"
    assert after_body(f"<p>Part of the bill is the {link} Act.</p>") == [
        "Part of the bill is the Multilateral Alignment of Technology Control on Hardware (Match) Act."
    ]
    assert after_body(f"<p>Read more: {link}.</p><p>{link} is here.</p><div>See the {link} page.</div>") == []


OTHER = "Rival Bolt Inc fired its chief after a fire killed nine workers in Texas on Sunday."


@pytest.mark.parametrize(
    "name",
    [
        "more-stories", "moreStories", "most-read", "read-more", "read_next", "up-next", "also-read", "teaser", "story-card",
        "recommendation", "you-may-like", "you-may-also-like", "discussion", "replies", "responses", "author-bio",
        "about-author", "image-description", "photo-legend", "see-also", "further-reading", "more-on-this", "latest-news",
        "inline-story", "card-list", "citations", "references", "user-posts",
        "poll", "legal", "privacy", "regwall",
    ],
)  # fmt: skip
def test_a_box_for_other_stories_or_readers_is_not_the_article(name: str) -> None:
    assert after_body(f"<div class='{name}'><h3><a href=x>Bolt fires chief</a></h3><p>{OTHER}</p></div>") == []


@pytest.mark.parametrize(
    "heading",
    [
        "Related stories", "Related", "Most read", "Comments", "3 comments", "Comments (12)", "Read more", "More from Acme News",
        "You may also like", "About the author", "Mehr zum Thema", "Lesen Sie auch", "Kommentare", "À lire aussi",
        "References", "Journal References", "Cite This Page", "Story Source", "Quellen", "Sources",
        "Sur le même sujet", "Más noticias", "Te puede interesar", "Leia também", "Leggi anche", "Articoli correlati",
    ],
)  # fmt: skip
def test_what_stands_under_a_heading_for_other_stories_is_not_the_article(heading: str) -> None:
    listed = f"<ul><li><a href=x>Bolt fires chief</a> {OTHER}</li></ul>"
    assert after_body(f"<h2>{heading}</h2>{listed}<h2>What is next</h2><p>{CLAIM}</p>") == [CLAIM]
    # In a box of its own, only the box is left out.
    assert after_body(f"<section><h3>{heading}</h3><p>{OTHER}</p></section><p>{CLAIM}</p>") == [CLAIM]
    assert after_body(f"<section aria-label='{heading}'><p>{OTHER}</p></section><p>{CLAIM}</p>") == [CLAIM]


def test_a_heading_of_the_story_itself_is_not_one_for_other_stories() -> None:
    assert after_body(f"<h2>Related party deals grew</h2><p>{CLAIM}</p>") == [CLAIM]
    assert after_body(f"<h2>Comments by the minister</h2><p>{CLAIM}</p>") == [CLAIM]


def test_every_sentence_read_from_a_broken_page_is_one_of_the_page() -> None:
    html = f"<p>He said that<br/>the plant<svg><path></svg> was sold.</p><p>{CLAIM}<p>No one knows<div>Ad</div>why.</p>"
    offered = [piece for part in after_body(html) for piece in sentences(part) if stands_alone(piece)]
    assert offered == [CLAIM]
