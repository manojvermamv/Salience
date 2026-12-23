"""What a page says besides its article: notices, offers of a subscription, checks for programs, labels."""

from __future__ import annotations

import re
from collections.abc import Sequence

from salience.research.proof import ends_in_a_short_form



def _any_of(*shapes: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{'|'.join(shapes)})(?!\w)", re.IGNORECASE)


# What a paragraph about cookies, personal data or a subscription speaks of. In six languages, like all of this file.
_NOTICE = _any_of(
    r"cookies?|consent|personal data|privacy (?:policy|settings|notice|cent(?:er|re)|choices)|accept all|reject all",
    r"newsletters?|sign up for|(?:in|to) your inbox|subscri(?:be|ption|bers?)|terms of (?:use|service)|ad ?blocker",
    r"javascript|all rights reserved",
    r"personenbezogene[nr]? daten|datenschutz\w*|einwilligung|zustimmung|abos?|abonnement|nutzungsbedingungen",
    r"données (?:personnelles|à caractère personnel)|consentement|confidentialité|abonnements?",
    r"datos personales|consentimiento|privacidad|suscripción|dados pessoais|consentimento|privacidade|assinatura",
    r"dati personali|consenso|informativa|abbonamento",
)
# Only what surely does: German "ihre", Spanish "puede" and Portuguese "seu" are also said of others.
_SPEAKS_TO_THE_READER = _any_of(
    r"you|your|we (?:and our|use|value|may)|all rights reserved",
    r"(?-i:(?<=[a-zäöüß,] )(?:Sie|Ihre?[mnrs]?|Ihnen))|du|deine?[mnrs]?|dir|wir und unsere",
    r"vous|votre|vos|nous utilisons|et nous|puedes|tus?|usted|nosotros y|você|nós e|puoi|tuo|tua|tuoi|noi e",
)
# What is said nowhere but in a notice about data. Two of these are enough, whoever they speak to.
_DATA_USE = _any_of(
    r"(?:our|unsere[nr]?|notre|nuestra|nossa|nostra) (?:privacy|datenschutz|politique de|política de|informativa)\w*",
    r"(?:withdraw|retirer|retirar|revocar|revocare|revogar) .{0,20}\bconsen\w+|einwilligung widerrufen",
    r"(?:our|and) (?:\d+ )?(?:partners|vendors)|(?:partners|vendors) (?:is|are|do|and)|with (?:the help of )?vendors",
    r"(?:access|store) information on a device|precise geolocation(?: data)?|device characteristics"
    r"|link different devices",
    r"identify devices|personali[sz]ed (?:advertising|ads)(?: and content)?|content measurement|audience research",
    r"legitimate (?:business )?interest|combine data",
    r"unsere (?:\d+ )?partner|(?:auf|von) (?:ihrem|einem|deinem) gerät|genaue standortdaten|geräteeigenschaften",
    r"(?:anzeigen|werbung) und inhalte|personalisierte (?:anzeigen|werbung)|berechtigte[nsm]? interesses?"
    r"|wir verarbeiten daten",
    r"nos (?:\d+ )?partenaires|publicités? et (?:du )?contenus? personnalisés?|intérêt légitime|mesure de performance",
    r"études d['’]audience|géolocalisation précises?|sur un (?:appareil|terminal)|développement de services",
    r"nuestros (?:\d+ )?socios|(?:publicidad|anuncios) y contenido personalizados|interés legítimo"
    r"|localización geográfica",
    r"(?:medición|investigación) de (?:publicidad|audiencia|contenido)|en un dispositivo|desarrollo de servicios",
    r"nossos (?:\d+ )?parceiros|(?:publicidade|anúncios) e conteúdo personalizados|interesse legítimo"
    r"|pesquisa de público",
    r"medição de publicidade|em um dispositivo|geolocalização precis[oa]s?|desenvolvimento de serviços",
    r"nostri (?:\d+ )?partner|(?:annunci|pubblicità) e contenuti personalizzati|interesse legittimo|su un dispositivo",
    r"misurazione delle prestazioni|ricerche sul pubblico|geolocalizzazione precis[ai]|sviluppo di servizi",
)
_QUOTED = re.compile(r"“[^“”]*”|\"[^\"]*\"")
# Said only where the rest of a text is kept from the reader.
_STORY = r"(?:article|story|report|content|post)"
_WALL = _any_of(
    r"(?:subscribe|sign[ -]?(?:in|up)|log[ -]?in|register|create (?:an?|your) (?:free )?account"
    r"|become an? (?:member|subscriber))"
    r"\b.{0,40}\b(?:to|and) (?:continue|keep|read|finish|unlock|access|view)",
    r"to (?:continue|keep) reading|continue reading (?:with|for|in|by)|(?:want|like) to read more\?",
    rf"(?:read|get|see|unlock|finish) the (?:full|whole|complete|entire|rest of (?:the|this)) {_STORY}",
    rf"(?:rest|remainder) of (?:this|the) {_STORY}|\d+ ?% of (?:this|the) {_STORY}",
    rf"this is an? (?:premium|exclusive|paid|members?|subscribers?)(?:[ -]only)? {_STORY}",
    rf"this {_STORY} is (?:only |exclusively |exclusive |reserved |available |just )*(?:for"
    rf"|to) (?:\w+ ){{0,2}}(?:subscribers|members)",
    r"(?:for|to) (?:our |paid |premium )*(?:subscribers|members) only|(?:subscribers?|members?)[ -]only",
    r"(?:only|exclusively?) (?:for|to|available to) (?:our |paid |premium )*(?:subscribers|members)",
    r"(?:reached|used|hit) (?:your|the|all) .{0,30}\b(?:limit|free articles?)|last free (?:article|story)",
    r"free articles? (?:left|remaining)|already an? (?:subscriber|member)",
    r"nur für (?:unsere )?(?:abonnent\w+|mitglieder|registrierte)|weiterlesen (?:mit|nach|und)|(?:und"
    r"|jetzt) weiterlesen",
    r"(?:il vous )?reste \d+ ?%|réservée?s? (?:à|aux) (?:nos )?(?:abonnés|membres)|pour lire la suite"
    r"|la suite (?:est|de cet)",
    r"(?:contenido|artículo|noticia) (?:exclusiv[oa]|reservad[oa]) para|para (?:seguir|continuar) leyendo",
    r"(?:conteúdo|matéria|reportagem|artigo) (?:exclusiv[oa]|restrit[oa]) (?:para|a)|para (?:continuar|seguir) lendo",
    r"(?:contenuto|articolo) (?:riservato|esclusivo) (?:agli|ai|per)|per continuare a leggere",
    # To go on, the reader has to sign in, as somebody who has an account can.
    r"to continue,? (?:please )?(?:sign|log|register|subscribe)|already have an account\?"
    r"|(?:log|sign)[ -]?in to see (?:everything|it all|the (?:rest|full|whole))",
    r"um weiterzulesen|(?:bereits|schon) ein (?:konto|abo)\?|(?:bereits|schon) (?:abonnent\w*|registriert)\?",
    r"pour (?:continuer|poursuivre),? (?:\w+ )?(?:connectez|identifiez|inscrivez|abonnez)-vous"
    r"|déjà (?:abonnée?|inscrite?|un compte) ?\?",
    r"(?:para|per) continuare?,? (?:inicia|regístrate|identifícate|suscríbete|faça login|entre|cadastre-se|assine"
    r"|accedi|registrati|abbonati)",
    r"ya tienes? (?:una )?cuenta\?|ya eres suscriptora?\?|já tem (?:uma )?conta\?|já é assinante\?"
    r"|hai già un (?:account|abbonamento)\?|sei già abbonat[oa]\?",
    # Here the free part ends. The rest is sold, or is for those who pay.
    r"end of (?:the|this|your) (?:free )?(?:preview|sample|excerpt)|ende der (?:\w+ )?(?:vorschau|leseprobe)"
    r"|fin de l['’](?:extrait|aperçu)|fin de la vista previa|fim da (?:prévia|amostra)|fine dell['’]anteprima",
    r"keep reading for (?:only |just )?(?:free|[$€£]\d+)"
    r"|(?:subscribers|members) (?:can )?(?:get|read|see) (?:the rest|on(?=\W*$)|everything)",
    rf"unlock (?:this|the) {_STORY}|(?:buy|purchase|get) access to this {_STORY}|(?:buy|purchase) this {_STORY}",
    rf"full (?:text|{_STORY}) (?:is|can be read|can be found) (?:only )?in (?:the|our) (?:print|digital|paper) edition",
    r"(?:diesen|den) (?:artikel|beitrag|text) (?:freischalten|kaufen)|(?:débloque[rz]|achete[rz]) cet article"
    r"|(?:desbloquea|compra) este artículo|(?:desbloqueie|compre) est[ea] (?:artigo|matéria|conteúdo)"
    r"|(?:sblocca|acquista) (?:questo|l['’]) ?articolo",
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
_OFFER = _any_of(
    r"(?:full|quick|unlimited|instant) access|subscribe|subscriptions?|(?:free|paid|week|month) trial"
    r"|free trial|paywall",
    r"become a member|membership|(?:exclusive to|for) (?:paying |registered )?(?:members|subscribers)"
    r"|premium (?:article|content)",
    r"(?:free|your|an) account (?:to|and|now)|choose a plan",
    r"abos?|abonnements?|abonnent\w*|abonnieren|probe(?:abo|monat|woche)\w*|mitglied werden|(?:jetzt"
    r"|bitte) (?:anmelden|testen)",
    r"abonnez-vous|abonnés?|abonnements?|essai gratuit|devenez membre|créez (?:un|votre) compte",
    r"suscr[ií]be\w*|suscripci(?:ón|ones)|suscriptor\w*|inicia sesión|prueba gratis|crea (?:una|tu) cuenta",
    r"assine|assinaturas?|assinantes?|faça login|cadastre-se|teste grátis|crie (?:uma|sua) conta",
    r"abbonati|abbonamenti?|abbonarsi|prova gratuita|crea un account",
    r"(?:[$€£] ?\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)? ?(?:€|euros?|dollars?)) ?(?:/|an?|per|pro|im|par|al|por|all?a?|le) ?"
    r"(?:week|month|year|woche|monat|jahr|mois|semaine|mes|semana|año|mês|ano|mese|settimana|anno)",
)
_ASKS = re.compile(
    r"(?:^|[.!?] )(?:Subscribe|Join|Start|Unlock|Get|Try|Become|Jetzt|Testen|Lesen|Abonnez|Profitez"
    r"|Suscr[ií]b|Prueb|Assin|Abbon"
    r"|Prova)"
)
# An offer of something else than the rest of the story.
_OF_OTHER_THINGS = _any_of(
    r"newsletters?|podcasts?|youtube|whatsapp|telegram|rss|alerts?|briefing",
    r"channels?|kanal|cana(?:l|le|is)",
)
_FEWEST_WORDS_IN_AN_OFFER = 4
# About the writer or the house, at the end of a story.
_HOUSE_NOTE = _any_of(
    r"(?:is|was|has (?:been|worked as)) (?:an? |the )?(?:[\w-]+ ){0,4}(?:reporter|editor|writer|journalist"
    r"|correspondent|columnist)"
    r" (?:at|for|with|covering|based)",
    r"earns? an? (?:small |affiliate )?commission|subject to copyright|may not be reproduced",
    r"(?:contact|reach|email) \w+ (?:at|by|via) .{0,40}(?:@|e-?mail).*",
)
_LONGEST_NOTICE = 300

NO_ARTICLE = "No article text was found on the page."
PAID = "The page shows the whole article only to subscribers."
BLOCKED = "The page asked for a check that only a person can pass."
NOTICE_ONLY = "The page showed a notice about cookies or privacy instead of the article."


def is_notice(text: str) -> bool:
    """Whether a paragraph speaks of cookies, privacy or a subscription to its reader."""
    # Someone quoted in a story also says "you" and "we".
    said = _QUOTED.sub("", text)
    return (_NOTICE.search(text) is not None and _SPEAKS_TO_THE_READER.search(said) is not None) or (
        len({found.lower() for found in _DATA_USE.findall(said)}) > 1
    )


def is_house_note(text: str) -> bool:
    """Whether a paragraph is about the writer or the house. Only at the end: a story can be about a reporter."""
    return _HOUSE_NOTE.search(_QUOTED.sub("", text)) is not None


_STOP = r"[.!?…。！？؟।۔]"
_ENDS_WITH_STOP = re.compile(_STOP + r"[\"'”’»“)\]]*$")
_ENDS_OPEN = re.compile(r"(?::|…|\.\.)$")
_LONG_ENOUGH = 100
_MOST_WORDS_IN_A_LABEL = 4


def ends_a_sentence(text: str) -> bool:
    """Whether the line's last sentence is finished. In languages without full stops a line's end has to do."""
    if _ENDS_OPEN.search(text) or ends_in_a_short_form(text):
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
    # A person in the story can also say these things.
    notices = [_QUOTED.sub("", text) for text in shown if len(text) <= _LONGEST_NOTICE]
    if any(map(_BLOCK.search, notices)):
        return BLOCKED
    if any(map(_WALL.search, notices)):
        return PAID
    texts = [text for text in shown if reads_as_text(text)]
    in_notices = sum(len(text) for text in texts if is_notice(text))
    return NOTICE_ONLY if in_notices * 2 > sum(map(len, texts)) else NO_ARTICLE


def offers_more(outside: Sequence[str], last: Sequence[str]) -> bool:
    """Whether a line speaks of a subscription, a trial or an account to its reader: then there is more to read.

    Outside the story any such line does. `last` are the story's last paragraphs: they can also report on an offer.
    """
    return any(map(_is_offer, outside)) or any(
        _is_offer(said) and (_ASKS.search(said) or _SPEAKS_TO_THE_READER.search(said))
        for said in (_QUOTED.sub("", text) for text in last)
    )


def _is_offer(text: str) -> bool:
    return (
        _FEWEST_WORDS_IN_AN_OFFER <= len(text.split())
        and len(text) <= _LONGEST_NOTICE
        and _OFFER.search(text) is not None
        and _OF_OTHER_THINGS.search(text) is None
    )


# Headings of boxes for other stories, for readers' comments and about the author. "X" stands for anything short.
_FOR_OTHERS = re.compile(
    "|".join(
        shape.replace("X", ".{1,40}")
        for shape in (
            # English
            r"related(?: (?:stor(?:y|ies)|articles?|news|topics?|posts?|content|reading|links?|coverage|videos?))?",
            r"(?:the )?(?:most|also) (?:read|popular|viewed|shared|commented)(?: X)?",
            r"(?:popular|trending|latest|recommended|top)(?: (?:now|today|stories|articles|news|posts|reading"
            r"|for you))?",
            r"read (?:more|next|also|on)(?: X)?|up next|what to read next|see also|further reading|more to read",
            r"more (?:stories|news|articles|posts|coverage)(?: X)?|more (?:from|on|about|in) X",
            r"you (?:may|might) (?:also )?(?:like|be interested in)(?: X)?|share this(?: \w+)?|tags|topics",
            r"(?:leave|post|add|write) a (?:comment|reply)|(?:join|start) the (?:discussion|conversation)",
            r"(?:journal |story )?(?:references?|sources?)|cite this (?:page|article)|quellen|bibliography",
            r"comments?|replies|responses|discussion|about the (?:authors?|writers?)|(?:our )?newsletters?",
            # German
            r"mehr (?:zum thema|aus|von|zu|über|lesen)(?: X)?|(?:auch )?zum thema|lesen sie (?:auch|mehr"
            r"|weiter)(?: X)?",
            r"das könnte (?:sie|dich|ihnen) X|kommentare?|meistgelesen(?: X)?|empfohlen(?: X)?|über d(?:en"
            r"|ie) autor(?:in|en)?",
            r"(?:verwandte|weitere|ähnliche) (?:artikel|themen|beiträge|meldungen|nachrichten)(?: X)?",
            # French
            r"(?:[àa] )?lire (?:aussi|également|ensuite|la suite)(?: X)?|sur le même (?:sujet|thème)|voir aussi",
            r"(?:articles?|sujets?|contenus?) (?:liés?|associés?|similaires?|recommandés?)|les plus (?:lus|populaires"
            r"|commentés)",
            r"commentaires?|vous (?:aimerez|pourriez) X|à propos de l['’]aut(?:eure?|rice)|dans la même rubrique",
            # Spanish and Portuguese
            r"(?:más|otras|mais|outras) (?:noticias|notícias|información|artículos|artigos|historias|sobre|de|en"
            r"|em)(?: X)?",
            r"(?:noticias|notícias|art[ií]culos|artigos|temas|matérias|contenidos?|conteúdos?) relacionad[oa]s?"
            r"|relacionad[oa]s?",
            r"(?:quizás |también )?(?:te|le) (?:puede|podría|pueden) interesar|(?:lo más|as mais"
            r"|mais) (?:le[ií]d[oa]s?|vist[oa]s?)",
            r"(?:lee|leer|ver|vea|leia|veja) (?:también|más|também|mais)(?: X)?|coment[aá]rios?",
            r"você (?:também )?pode (?:gostar|se interessar)(?: X)?|sobre (?:el|la|o|a) autora?"
            r"|recomendad[oa]s?(?: X)?",
            # Italian
            r"leggi anche(?: X)?|vedi anche|(?:articoli|notizie|contenuti) (?:correlat[ie]|consigliat[ie]|simili)"
            r"|correlati",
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
