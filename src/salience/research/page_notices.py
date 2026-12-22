"""What a page says besides its article: notices, offers of a subscription, checks for programs, labels."""

from __future__ import annotations

import re
from collections.abc import Sequence

# English, like most of what follows: in other languages a notice is only known by its class or its length.
_NOTICE = re.compile(
    r"\b(?:cookies?|consent|legitimate interest|privacy (?:policy|settings|notice|cent(?:er|re)|choices)|personal data|"
    r"accept all|reject all|newsletters?|sign up for|(?:in|to) your inbox|subscri(?:be|ption|bers?)|"
    r"terms of (?:use|service)|ad ?blocker|javascript|all rights reserved)\b",
    re.IGNORECASE,
)
_SPEAKS_TO_THE_READER = re.compile(
    r"\b(?:you|your)\b|\bwe (?:and our|use|value|may)\b|\ball rights reserved\b", re.IGNORECASE
)
_QUOTED = re.compile(r"“[^“”]*”|\"[^\"]*\"")
_WALL = re.compile(
    r"\b(?:subscribe|sign[ -]?(?:in|up)|log[ -]?in|register|create (?:an?|your) (?:free )?account|"
    r"become an? (?:member|subscriber))\b.{0,40}\b(?:to|and) (?:continue|keep|read|finish|unlock|access|view)\b"
    r"|\bto (?:continue|keep) reading\b"
    r"|\b(?:for|to) (?:our |paid |premium )*(?:subscribers|members) only\b|\b(?:subscribers?|members?)[ -]only\b"
    r"|\b(?:only|exclusively?) (?:for|to|available to) (?:our |paid |premium )*(?:subscribers|members)\b"
    r"|\b(?:reached|used|hit) (?:your|the|all) .{0,30}\b(?:limit|free articles?)\b"
    r"|\bfree articles? (?:left|remaining)\b|\balready an? (?:subscriber|member)\b",
    re.IGNORECASE,
)
_BLOCK = re.compile(
    r"\b(?:verify|confirm|make sure|check)(?: that)? you(?: are|['’]re) (?:an? |not an? )?(?:human|robot|bot)\b"
    r"|\bnot a robot\b|\byou were a bot\b|\bunusual (?:traffic|activity) from\b|\bchecking your browser\b"
    r"|\baccess(?: to this page)?(?: has been| is)? denied\b"
    r"|\brequired part of this (?:site|page) could(?: not|n['’]t) load\b"
    r"|\benable (?:javascript|cookies)\b|\b(?:cookies|javascript)(?: and \w+)? (?:is|are|to be) (?:enabled|disabled)\b",
    re.IGNORECASE,
)
# These words can also be the story's own, so they count only outside it.
_OFFER = re.compile(r"\b(?:full|quick|unlimited|instant) access\b", re.IGNORECASE)
_LONGEST_NOTICE = 300

NO_ARTICLE = "No article text was found on the page."
PAID = "The page shows the whole article only to subscribers."
BLOCKED = "The page asked for a check that only a person can pass."
NOTICE_ONLY = "The page showed a notice about cookies or privacy instead of the article."


def is_notice(text: str) -> bool:
    """Whether a paragraph speaks of cookies, privacy or a subscription to its reader."""
    # Someone quoted in a story also says "you" and "we".
    said = _QUOTED.sub("", text)
    return _NOTICE.search(text) is not None and _SPEAKS_TO_THE_READER.search(said) is not None


_STOP = r"[.!?…。！？؟।۔]"
_ENDS_WITH_STOP = re.compile(_STOP + r"[\"'”’»“)\]]*$")
_ENDS_OPEN = re.compile(r"(?::|…|\.\.)$")
_LONG_ENOUGH = 100
_MOST_WORDS_IN_A_LABEL = 4


def ends_a_sentence(text: str) -> bool:
    """Whether the line's last sentence is finished. In languages without full stops a line's end has to do."""
    if _ENDS_OPEN.search(text):
        return False
    return _ENDS_WITH_STOP.search(text) is not None or any(
        letter.isalpha() and letter.lower() == letter.upper() for letter in text[-20:]
    )


def reads_as_text(text: str) -> bool:
    """Whether a line is made of sentences. A label, a menu, a name or a headline is not."""
    if _ENDS_OPEN.search(text):
        # "He said on Monday:", but not "Read also:" or "Loading comments...".
        return len(text.split()) > _MOST_WORDS_IN_A_LABEL
    if _ENDS_WITH_STOP.search(text):
        return True
    # Something may follow the last full stop. Some languages have none; they have no small letters either.
    has_sentence = re.search(_STOP + r"\s", text) or not any(map(str.islower, text))
    return len(text) >= _LONG_ENOUGH and bool(has_sentence)


def why_nothing(shown: Sequence[str]) -> str:
    """The likeliest reason why a page that shows these lines holds no article."""
    notices = [text for text in shown if len(text) <= _LONGEST_NOTICE]
    if any(map(_BLOCK.search, notices)):
        return BLOCKED
    if any(map(_WALL.search, notices)):
        return PAID
    texts = [text for text in shown if reads_as_text(text)]
    in_notices = sum(len(text) for text in texts if is_notice(text))
    return NOTICE_ONLY if in_notices * 2 > sum(map(len, texts)) else NO_ARTICLE


def offers_more(outside: Sequence[str]) -> bool:
    """Whether a line outside the story offers access to more than the page shows."""
    return any(len(text) <= _LONGEST_NOTICE and _OFFER.search(text) for text in outside)


# Headings of boxes for other stories, for readers' comments and about the author. "X" stands for anything short.
_FOR_OTHERS = re.compile(
    "|".join(
        shape.replace("X", ".{1,40}")
        for shape in (
            # English
            r"related(?: (?:stor(?:y|ies)|articles?|news|topics?|posts?|content|reading|links?|coverage|videos?))?",
            r"(?:the )?(?:most|also) (?:read|popular|viewed|shared|commented)(?: X)?",
            r"(?:popular|trending|latest|recommended|top)(?: (?:now|today|stories|articles|news|posts|reading|for you))?",
            r"read (?:more|next|also|on)(?: X)?|up next|what to read next|see also|further reading|more to read",
            r"more (?:stories|news|articles|posts|coverage)(?: X)?|more (?:from|on|about|in) X",
            r"you (?:may|might) (?:also )?(?:like|be interested in)(?: X)?|share this(?: \w+)?|tags|topics",
            r"(?:leave|post|add|write) a (?:comment|reply)|(?:join|start) the (?:discussion|conversation)",
            r"comments?|replies|responses|discussion|about the (?:authors?|writers?)|(?:our )?newsletters?",
            # German
            r"mehr (?:zum thema|aus|von|zu|über|lesen)(?: X)?|(?:auch )?zum thema|lesen sie (?:auch|mehr|weiter)(?: X)?",
            r"das könnte (?:sie|dich|ihnen) X|kommentare?|meistgelesen(?: X)?|empfohlen(?: X)?|über d(?:en|ie) autor(?:in|en)?",
            r"(?:verwandte|weitere|ähnliche) (?:artikel|themen|beiträge|meldungen|nachrichten)(?: X)?",
            # French
            r"(?:[àa] )?lire (?:aussi|également|ensuite|la suite)(?: X)?|sur le même (?:sujet|thème)|voir aussi",
            r"(?:articles?|sujets?|contenus?) (?:liés?|associés?|similaires?|recommandés?)|les plus (?:lus|populaires|commentés)",
            r"commentaires?|vous (?:aimerez|pourriez) X|à propos de l['’]aut(?:eure?|rice)|dans la même rubrique",
            # Spanish and Portuguese
            r"(?:más|otras|mais|outras) (?:noticias|notícias|información|artículos|artigos|historias|sobre|de|en|em)(?: X)?",
            r"(?:noticias|notícias|art[ií]culos|artigos|temas|matérias|contenidos?|conteúdos?) relacionad[oa]s?|relacionad[oa]s?",
            r"(?:quizás |también )?(?:te|le) (?:puede|podría|pueden) interesar|(?:lo más|as mais|mais) (?:le[ií]d[oa]s?|vist[oa]s?)",
            r"(?:lee|leer|ver|vea|leia|veja) (?:también|más|também|mais)(?: X)?|coment[aá]rios?",
            r"você (?:também )?pode (?:gostar|se interessar)(?: X)?|sobre (?:el|la|o|a) autora?|recomendad[oa]s?(?: X)?",
            # Italian
            r"leggi anche(?: X)?|vedi anche|(?:articoli|notizie|contenuti) (?:correlat[ie]|consigliat[ie]|simili)|correlati",
            r"(?:ti )?potrebbe(?:ro)? (?:anche )?X|(?:i più|le più) (?:letti|lette|visti)|comment[io]|per approfondire",
            r"altr[ie] (?:notizie|storie|articoli)(?: X)?|sull['’]autor[ei]",
        )
    ),
    re.IGNORECASE,
)


def is_for_other_stories(heading: str) -> bool:
    """Whether what stands under the heading is something else than the article."""
    # Without what only counts or points: "3 comments", "Comments (12)", "Read more:".
    bare = re.sub(r"^[\d\s.,]+|[\s\d().,:»›>-]+$", "", heading)
    return len(bare) <= 80 and _FOR_OTHERS.fullmatch(bare) is not None
