"""Words that hold something back: that it is only alleged, feared, planned or passed on, in six languages.

Each language has four lists, from the greatest distance to a fact to the smallest:

- `doubted`: somebody is accused or suspected of it, or denies it, or it is a rumour.
- `open`: it may happen or be so, is feared, planned, expected, asked for, somebody's view, or hangs on a condition.
- `coming`: it is said to happen later.
- `told`: it is passed on as somebody's words.

`SURE` words always mean this. `LOOSE` ones often do and can also mean something else ("trial", "wird", "si"), so they
are only ever taken as a sign that something was held back, never as proof that it still is.

No list can hold every way of saying this, so a text without a mark is not proof of a fact.

An entry is a regular expression for whole words. Text is matched with single spaces; "~" stands for a few words in between and "@"
for the start of a sentence.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

Level = Literal["doubted", "open", "coming", "told"]
Marks = Mapping[str, Mapping[Level, str]]

SURE: Marks = {
    "en": {
        "doubted": r"""
            alleg\w+|accus\w+|reportedly|supposedly|purportedly|purported|rumou?r\w*|unconfirmed|unproven|unverified
            (?:is|are|was|were|be|been) (?:\w+ly )?(?:said|believed|thought|understood|reported|claimed|presumed) to
            suspects? (?:that|him|her|them|of)|suspected|suspecting|suspicions?
            (?:is|are|was|were) (?:a |the )?suspects?|charged (?:~ )?with|charges? (?:of|against)
            fac(?:es?|ed|ing) (?:~ )?charges?|without charge|indict\w*|prosecut\w+|plaintiffs?|lawsuits?|su(?:es|ed|ing)
            pleaded|pleads|on trial|stands? trial|stood trial|under investigation|investigated (?:for|over)
            questioned (?:~ )?(?:over|about)|claim(?:s|ed|ing)? (?:that|to)|(?:may|might|could) (?:not )?(?:well )?have
            appear(?:s|ed)? to (?:have|show)|seem(?:s|ed)? to have|according to (?:reports|rumou?rs|sources)
            den(?:y|ies|ied|ying|ials?)|refut\w+|disput(?:e|es|ed|ing)|no (?:truth|proof|evidence)
            (?:not|never|cannot|\w+n't) (?:\w+ )?(?:confirm\w*|prov\w+|show\w*|establish\w*)
            reject(?:s|ed|ing)? (?:~ )?(?:claims?|reports?|allegations?|suggestions?|charges?)
            """,
        "open": r"""
            could(?! not\b| only\b)|might|(?-i:may)|perhaps|possibly|maybe|probably|likely|unlikely|apparently|if|unless
            whether|provided(?: that)?|as long as|on condition|conditional|depend\w* on|subject to|pending|in case
            fear(?:s|ed|ing)?|worr(?:y|ies|ied)|warn\w*|threat\w*|consider(?:s|ing)|weigh(?:s|ing)|mull\w*
            in (?:\w+ )?talks|appears? to|seems? to|speculat\w+|plan(?:s|ned|ning)? (?:to|for|on)
            (?:is|are|was|were) planned|intend\w*|aim(?:s|ed|ing)? to|hop(?:e|es|ed|ing)|want(?:s|ed|ing)? (?:~ )?to
            seek(?:s|ing)? to|sought to|expect\w*|forecast\w*|predict\w*|projected|anticipat\w*|propos\w+|promis\w*
            pledg\w*|vow(?:s|ed|ing)?|agree(?:s|d)? to|ought to
            (?:is|are|was|were|be|looks?|seems?) (?:~ )?(?:due|set|scheduled|supposed|meant|slated|poised|about|ready|bound) to
            brac(?:es?|ed|ing) (?:~ )?for|pencil\w* in|on (?:course|track|schedule) (?:to|for)|barring|assuming|on the (?:verge|brink|cusp) of|close to \w+ing
            (?:has|have|had) yet to|prepar(?:es|ed|ing) (?:to|for)|appl(?:y|ies|ied|ying) (?:to|for)|in theory|on paper
            signs? (?:that|of)|under (?:a|the) (?:bill|proposal|draft|deal)
            """,
        "coming": r"""
            (?-i:will)|won't|\w+'ll|would|wouldn't|shall|going to
            (?:is|are) to (?!the|an?|its?|their|his|her|this|that)\w+
            """,
        "told": r"""
            sa(?:y|ys|id|ying)|tells?|told
            according(?= to )(?! to (?:[\w'-]+ ){0,6}?(?:figures|data|statistics|records|results|gauge|count|census|filings?)\b)
            wr(?:ote|ites)|stat(?:es|ed|ing) that|add(?:s|ed) that|argu\w+|insist\w*|contend\w*|boast\w*
            in the (?:eyes|view|opinion) of|maintain(?:s|ed) that|believ\w+|thinks?|thought|estimat\w+|testif\w+
            cit(?:es|ed|ing)|quot\w+|report(?:s|ed) that|as reported by|in the words of
            """,
    },
    "de": {
        "doubted": r"""
            vorw[uü]rf\w*|vorgeworfen|vorzuwerfen|w(?:irft|erfen|arf|arfen) (?:~ )?vor|beschuldig\w*|bezichtig\w*
            angeblich\w*|mutmaßlich\w*|vermeintlich\w*|verdächt\w*|verdacht\w*|(?:tat|haupt)verdächtig\w*|angeklagt\w*
            anklag\w*|staatsanw[aä]lt\w*|soll(?:en|te|ten)? ~ (?:haben|sein)|gerücht\w*|ermittlung\w*|ermittelt
            behaupt\w*|strafanzeige\w*|bestreit\w*|bestritt\w*|dementi\w*|leugne\w*
            (?:weist|wies|weisen|wiesen) (?:~ )?zurück
            """,
        "open": r"""
            könnt\w*|dürft\w*|möglich\w*|vielleicht|wahrscheinlich\w*|womöglich|eventuell|vermutlich|offenbar
            anscheinend|falls|sofern|ob|befürcht\w*|fürcht\w*|warn\w*|droh\w*|erwäg\w*|vorausgesetzt|unter der bedingung
            vorbehaltlich|es sei denn|plan(?:t|en|te|ten)|geplant\w*|beabsichtig\w*|will|woll(?:en|te|ten)|möcht\w*
            soll(?:en|te|ten)?(?! ~ (?:haben|sein)\b)|erwart\w*|voraussichtlich\w*|vorgesehen|hoff(?:t|en|te|ten)
            anstreb\w*|versprach\w*|versprich\w*|versprochen|vorschlag\w*|vorgeschlagen|schl(?:ägt|ug|agen) (?:~ )?vor
            """,
        "coming": r"(?:wird|werden) ~ (?:haben|sein)|würd\w*",
        "told": r"""
            sag(?:t|en|te|ten)|gesagt|laut|zufolge|nach (?:~ )?(?:angaben|ansicht|aussage|auffassung)|erklär(?:t|te|ten)
            mitgeteilt|mitteil\w*|teil(?:t|te|ten) (?:~ )?mit|h(?:eißt|ieß) es|berichte(?:t|te|ten)|mein(?:t|te|ten)
            glaub(?:t|en|te|ten)|schätz(?:t|en|te|ten)|beton(?:t|te|ten)|zitiert\w*|so (?:der|die|das)
            """,
    },
    "fr": {
        "doubted": r"""
            accus\w+|allég\w+|présumé\w*|prétend\w*|soupçon\w*|suspect\w*|mis(?:e|es)? en (?:examen|cause)|inculp\w*
            poursuivie?s? pour|procureur\w*|plaignant\w*|plainte|aurai(?:t|ent)|serai(?:t|ent)|rumeur\w*|supposé\w*
            reproch\w*|démen(?:t|ti|tie|tis|tent|tir)|ni(?:e|ent|é|er|ait)|réfut\w*|contest(?:e|ent|é|er)
            """,
        "open": r"""
            pourrai(?:t|ent)|peut-être|probable\w*|sans doute|éventuel\w*|vraisemblabl\w*|apparemment|à condition
            sous réserve|pourvu que|à moins|en cas de|crai(?:nt|gnent|gnait)|redout\w*|menac\w*|envisag\w*|risqu\w*
            averti\w*|sembl\w*|prévoi\w*|prévu\w*|projett\w*|a l'intention|ont l'intention|ve(?:ut|ulent)|voulai\w*
            souhait\w*|esp(?:è|é)r\w*|devrai(?:t|ent)|s'attend\w*|attendue?s?|propos\w+|promet\w*|promis\w*|s'engag\w*
            """,
        "coming": r"(?:va|vont) (?:\w+ )?\w+(?:er|ir|re)|sera|seront|aura|auront",
        "told": r"""
            selon|d'après|dit|disent|disait|affirm\w+|déclar\w+|indiqu\w+|expliqu\w+|estim\w+|soutien\w*|soutenu|raconté
            a-t-(?:il|elle|on)|croi(?:t|ent)|pens(?:e|ent)
            """,
    },
    "es": {
        "doubted": r"""
            acus\w+|presunt\w*|supuest\w*|sospech\w*|imputad\w*|imput(?:a|an|ó|aron)|procesad\w*|investigad\w*
            denunci\w*|querell\w*|fiscalía\w*|habría\w*|rumor\w*|al parecer|aleg(?:a|an|ó|aron)|se le atribuy\w*|nieg\w*
            neg(?:ó|aron|ado|ar|aba|aban)|desmient\w*|desmint\w*|refut\w*|rechaz\w* (?:~ )?(?:acusaci|denuncia)\w*
            """,
        "open": r"""
            podría\w*|pudiera\w*|puede que|quizás?|tal vez|probable\w*|siempre que|a condición|salvo que|a menos que
            en caso de|teme|temen|temía\w*|temor\w*|amenaz\w*|advier\w*|advirt\w*|baraja\w*|sopesa\w*|parece\w*
            depend\w* de|plane(?:a|an|aba|aban|ó|aron|ando)|prevé\w*|prevén|previst\w*|tiene\w* (?:~ )?intención
            pretend\w*|quier\w*|quería\w*|esper(?:a|an|aba|aban)|propon\w*|propuso|propuest\w*|promet\w*|aspira\w*
            debería\w*|exig\w*|intent\w*
            """,
        "coming": r"va(?:n)? a \w+r|\w+r(?:á|án)",
        "told": r"""
            según|dij(?:o|eron)|dice\w*|afirm\w+|asegur(?:a|an|ó|aron)|señal(?:a|an|ó|aron)|indic(?:a|an|ó|aron)
            declar(?:a|an|ó|aron)|explic(?:a|an|ó|aron)|inform(?:a|an|ó|aron)|sostien\w*|sostuv\w*|manifest\w*|cree\w*
            estim(?:a|an|ó|aron)
            """,
    },
    "it": {
        "doubted": r"""
            accus\w+|presunt\w*|sospett\w*|indagat\w*|imputat\w*|procura|procuratore\w*|pm|denunci\w*|querel\w*
            avrebbe\w*|sarebbe\w*|a quanto pare|pare che|asserit\w*|rinviat\w* a giudizio|neg(?:a|ano|ato|ò|ava|avano)
            smenti\w*|confut\w*
            """,
        "open": r"""
            può darsi|forse|probabil\w*|a condizione|purché|a meno che|qualora|in caso di|tem(?:e|ono|eva|evano)
            timor\w*|minacci\w*|avvert\w*|sembr\w*|dipend\w* da\w*|rischi\w*|preved\w*|previst\w*
            intend(?:e|ono|eva|evano)|intenzion\w*|vuole|vogliono|voleva\w*|sper(?:a|ano|ava|avano)|in programma
            propon\w*|propost\w*|promett\w*|promess\w*|\w+rebbe(?:ro)?|mira\w* a|conta\w* di
            """,
        "coming": r"\w+r(?:à|anno)",
        "told": r"""
            (?<!il )(?<!del )(?<!al )(?<!nel )(?<!un )secondo (?:il|lo|la|i|gli|le|un|una|quanto|fonti|l'\w+|(?-i:[A-ZÀ-Ý])\w*)
            (?:ha|hanno) detto|dic(?:e|ono)|dichiar\w*|afferm\w*|spieg(?:a|ano|ato)|rifer\w*|sostien\w*|sostengono
            sostenut\w*|a detta|stando a\w*|riten\w*|ritien\w*|res(?:o|a) noto|stim(?:a|ano|ato)
            """,
    },
    "pt": {
        "doubted": r"""
            acus\w+|supost\w*|aleg\w+|suspeit\w*|investigad\w*|denunci\w*|indiciad\w*|ministério público|processad\w*
            teria|teriam|rumor\w*|neg(?:a|am|ou|aram|ando)|desment\w*|refut\w*|contest\w*|rejeit\w* (?:~ )?acusaç\w*
            """,
        "open": r"""
            poderia\w*|talvez|provavel\w*|provável|prováveis|desde que|a menos que|em caso de|teme|temem|temia\w*
            receia\w*|receio\w*|ameaç\w*|alert\w*|parece\w*|depend\w* d[eo]|planej\w*|prev(?:ê|eem|êem|ia|iam)
            previst\w*|pretend\w*|quer|querem|queria\w*|espera(?:m|va|vam)?|prop(?:ôs|õe|õem|ost\w+)|promet\w*|deve
            devem|deveria\w*|tenciona\w*
            """,
        "coming": r"(?:vai|vão) \w+r|\w{3,}rá|será|terá|irá|dará|fará",
        "told": r"""
            (?<!o )(?<!um )segundo (?:o|a|os|as|um|uma|fontes|dados|(?-i:[A-ZÀ-Ý])\w*)|de acordo com|disse\w*|diz|dizem
            afirm\w+|declar(?:a|am|ou|aram)|inform(?:a|am|ou|aram)|explic(?:a|am|ou|aram)|conforme|relat(?:a|am|ou|aram)
            sustent(?:a|am|ou|aram)|acredit\w*|estim(?:a|am|ou|aram)
            """,
    },
}

LOOSE: Marks = {
    "en": {
        "doubted": r"""
            suspects?|trials?|complaints?|claim(?:s|ed|ing)|probes?|investigat\w+|inquiry|inquiries|blam(?:e|es|ed|ing)
            in court|before (?:an? |the )?(?:court|jury|judge)|jury|wanted (?:for|over)|arrest\w*|detain\w*|in custody
            implicat\w*|finger|anonymous\w*|call(?:s|ed) (?:him|her|them)
            (?:is|are|was|were) (?:~ )?(?:false|untrue|wrong|not true)
            """,
        "open": r"""
            resigned to|lean(?:s|ed|ing)? towards?|all but \w+(?:ed|n)|convinced|certain|adamant
            in (?:~ )?(?:view|opinion|eyes|words|telling|judge?ment|estimation) of
            in (?:his|her|their|its|my|our|\w+'s) (?:view|opinion|eyes|words|telling|judge?ment|estimation)
            by (?:~ )?(?:account|reckoning|telling)|as far as|to hear ~ tell it|as ~ (?:sees?|tells?|puts?|ha(?:s|ve)) it
            @(?:for|to) (?:the (?!first|second|third|last|past|next|time|year|week|month|whole|rest|moment)|many |most |some |critics |(?-i:[A-Z])\w+)[^,.:]{0,60}[,:]
            (?:an?|the|its|their|his|her|under|new|draft) (?:\w+ )?plans?|planned|planning|risk(?:s|ed|ing)?|concerns?
            talks|look(?:s|ed|ing) (?:at|into)|explor(?:es|ing)|suggest\w*|should|drafts?|bids?
            call(?:s|ed|ing)? (?:~ )?(?:on|for)|ask(?:s|ed|ing)? (?:~ )?(?:to|for|if)|urg(?:es|ed|ing)|demand\w*
            request\w*|offer(?:s|ed)?|for sale|tr(?:y|ies|ied|ying) to|attempt\w*|sights on|wants?|chances?|odds
            likelihood|dr(?:aws?|ew|awn) up|still (?:needs?|must|has|have)|must still|is seen|are seen|ey(?:es|ed|eing)
            debat\w+|discuss\w*|fac(?:e|es|ed|ing)
            """,
        "coming": r"""
            tomorrow|(?:next|later this) (?:week|month|year|spring|summer|autumn|fall|winter|quarter|january|may)
            """,
        "told": r"""
            versions? of|at any rate|at least|so (?:they|he|she) says?
            reports?|heard
            \w+ that (?:the|an?|its?|he|she|they|his|her|their|there|\d+|(?-i:[A-Z])\w*)
            """,
    },
    "de": {
        "doubted": r"""
            prozess\w*|klag\w*|verklag\w*|falsch|untersuch\w*|festgenommen\w*|verhaft\w*|festnahme\w*|vor gericht
            gesucht
            """,
        "open": r"""
            überzeugt|sicher|zuneig\w*|tendier\w*|neig(?:t|en) (?:~ )?(?:zu|dazu)|so gut wie
            nach (?:~ )?(?:meinung|überzeugung|einschätzung|darstellung|lesart|eindruck|dafürhalten)|aus (?:der )?sicht|geht es (?:~ )?nach
            @(?!mit|seit|erst|jetzt|nicht|selbst|fast|dort|heut|laut|weit|einst|zuletzt|rund)\w+t (?:es|man|sich|der|die|das|den|dem|ein\w*|kein\w*) [^.]{3,80}?,
            @für (?:die|den|das|viele|manche|einige|(?-i:[A-ZÄÖÜ])\w+) (?:~ )?(?:ist|sind|steht|gilt|war|bleibt)
            wenn|wohl|prüf\w*|plan|pläne\w*|angst|sorge\w*|risik\w*|forder\w*|bitte\w*|streb\w*|kündig\w*|ankündig\w*
            angekündigt|verhand\w*|hängt|prognos\w*|rechne\w*|sieht ~ vor|ziel\w*|versuch\w*|scheint|scheinen
            vor dem aus|berät|berat\w*|verlang\w*|diskut\w*
            """,
        "coming": r"""
            wird|werden|werde|morgen|(?:nächst|kommend)\w* (?:woche|monat|jahr|quartal|frühjahr|sommer|herbst|winter)
            """,
        "told": r"""
            habe|sei|seien|hätte\w*|wäre\w*|gegenüber|bericht\w*|\w+,? dass
            """,
    },
    "fr": {
        "doubted": r"""
            parquet|enquêt\w*|procès|faux|rejet\w*|interpell\w*|arrêté\w*|garde à vue|jugée?s? pour|tribunal
            recherchée?s? pour
            """,
        "open": r"""
            aux yeux d\w*|convaincue?s?|résignée?s?|pench(?:e|ent) (?:pour|vers)|quasiment
            @à (?:l'en |les en |en )?\w+(?:er|ir|re)|de l'avis d\w*|de l'aveu|aux dires|au dire|à l'en croire
            @pour (?!la (?:première|deuxième|dernière|seconde)|le moment|l'instant|l'heure|l'année)(?:les |le |la |l'|beaucoup|certains |nombre |(?-i:[A-ZÀ-Ý])\w+)[^,.:]{0,60}[,:]
            si|s'ils?|étudi\w*|plans?|comptent?|entend\w*|doi(?:t|vent)|demand\w*|appel\w*|vis(?:e|ent) à|cherch\w* à
            objectif\w*|annonc\w*|négoci\w*|tent(?:e|ent|é|er) de|réfléchi\w*|réclam\w*|débat\w*|peu(?:t|vent)
            \w+(?:er|ir|dr|tr|vr|rr)(?:ait|aient)
            """,
        "coming": r"\w+(?:er|ir|dr|tr|vr|rr)(?:a|ont)|prochaine?s?|demain|d'ici",
        "told": r"""
            précis(?:e|ent|é)|assur(?:e|ent|é)|rapport\w*|cit(?:e|ent|é|ant)|ajout(?:e|ent|é)
            \w+ (?:que (?:les?|la|l'\w+|une?|des|ce\w*|sa|son|ses|leurs?|(?-i:[A-Z])\w*)|qu'\w+)
            """,
    },
    "es": {
        "doubted": r"""
            investiga\w*|fiscal(?:es)?|juicio|demand\w*|atribuy\w*|fals\w+|deten\w+|detuv\w*|arrest\w*|cargos
            tribunal\w*|juzgad\w*
            """,
        "open": r"""
            convencid[oa]s?|resignad[oa]s?|inclina\w* (?:por|a)|prácticamente
            a (?:~ )?(?:juicio|ojos|entender|decir) de\w*|en (?:~ )?(?:opinión|palabras|boca) de\w*|si (?:creemos|hacemos caso)
            @para (?!el (?:año|verano|invierno|otoño|mes|fin)|la (?:primera|próxima|temporada|primavera))(?:los |las |el |la |muchos |algunos |(?-i:[A-ZÀ-Ý])\w+)[^,.:]{0,60}[,:]
            si|plan(?:es)?|posible\w*|considera\w*|estudia\w*|preocup\w*|busca\w*|pid\w+|puede\w*|debe\w*|proyect\w*
            negocia\w*|objetivo\w*|anunci\w*|riesgo\w*|reclam\w*|debat\w*
            """,
        "coming": r"""
            próxim\w*|mañana|(?<!la )(?<!una )(?!(?:mayor|minor|bater|categor|librer|ingenier|teor|auditor|tesorer)ía)\w+ría[ns]?
            """,
        "told": r"""
            de acuerdo con|cuenta\w*|añad\w*|\w+ que (?:el|la|los|las|una?|su|sus|se|(?-i:[A-Z])\w*)
            """,
    },
    "it": {
        "doubted": r"""
            indagin\w*|inchiest\w*|process\w*|voci|contest\w*|fals\w+|respin\w*|arrest\w*|fermat\w*|tribunale
            """,
        "open": r"""
            convint[oaie]|rassegnat[oaie]|orientat[oaie] a\w*|praticamente|agli occhi d\w*
            a (?:~ )?(?:parere|giudizio|avviso|dire) d\w*|ad (?:avviso|opinione) d\w*|nell'opinione|nelle parole|@a[d]? (?:~ )?\w+(?:are|ere|ire)
            @per (?!la (?:prima|seconda|terza|prossima)|il (?:momento|mese|\d))(?:i |gli |le |il |la |molti |alcuni |l'\w+|(?-i:[A-ZÀ-Ý])\w+)[^,.:]{0,60}[,:]
            se|possibil\w*|valut\w*|pian[oi]|programm\w*|punta\w* a|chied\w*|chiest\w*|progett\w*|trattativ\w*|può
            possono|deve|devono|obiettiv\w*|annunci\w*|discut\w*|dibatt\w*
            """,
        "coming": r"prossim\w*|domani|entro",
        "told": r"""
            detto|comunica\w*|aggiun\w*|\w+ che (?:il|lo|la|i|gli|le|un\w*|si|l'\w+|(?-i:[A-Z])\w*)
            """,
    },
    "pt": {
        "doubted": r"""
            investiga\w*|julgamento\w*|réus?|apontad\w*|fals\w+|detid\w*|pres[oa]s?|responde\w*|tribunal\w*
            procurad[oa]s?
            """,
        "open": r"""
            no entender d\w*|convencid[oa]s?|convict[oa]s?|resignad[oa]s?|inclina\w* a|admite\w*|praticamente
            n[ao] (?:~ )?(?:opinião|visão|parecer|ótica) d\w*|aos olhos d\w*|nas palavras d\w*|@a (?:~ )?\w+(?:ar|er|ir) (?:em|n[ao]s?|por|pel[ao]s?|o|a|os|as)
            @para (?!a (?:primeira|próxima)|o (?:ano|verão|inverno|mês|fim))(?:os |as |o |a |muitos |alguns |(?-i:[A-ZÀ-Ý])\w+)[^,.:]{0,60}[,:]
            se|caso|plano\w*|pode\w*|possíve\w*|avali\w*|estuda\w*|considera\w*|visa\w*|ped(?:e|em|iu|iram)|busca\w*
            negocia\w*|objetivo\w*|anunci\w*|risco\w*|reivindic\w*|debat\w*
            """,
        "coming": r"próxim\w*|amanhã|\w+rão|(?<! a )(?<!uma )(?<!sua )(?<! da )(?<! na )(?<! à )(?!(?:maio|mino|bate|gale|pada|secreta|lote)ria)\w+[aei]riam?",
        "told": r"""
            conta|contam|contou|garant\w*|acrescent\w*|\w+ que (?:o|a|os|as|uma?|seus?|suas?|se|(?-i:[A-Z])\w*)
            """,
    },
}

# The commonest small words, to tell in which language a text is.
SMALL_WORDS: Mapping[str, str] = {
    "en": "the of and to in a is that for on was with as at by from has have had were are been it its which an be "
    "their his her not but this will after who than more now up out over into about all when there they he she we "
    "would could can said last year also only or so first between while before during no two people",
    "de": "der die das und ist von den dem des ein eine einer einem einen im am zu mit für auf nicht sich auch als nach "
    "bei aus hat haben wurde wurden wird werden sind war dass vor um in zum zur mehr über unter seit bis noch nur oder "
    "wie er sie es sein seine ihre kann neue neuen jahr",
    "fr": "le la les de des du un une et est dans pour que qui sur au aux par avec son sa ses été a ont pas ne plus en "
    "se il elle d l était plus moins entre cette ce comme mais ou depuis après leur leurs deux contre sans",
    "es": "el la los las de del un una y en que por con para se su al ha han es fue más como lo sus a no entre desde sin "
    "pero este esta sobre cuando hasta ya dos años",
    "it": "il lo la gli i le di del della dei delle dello un una e è in che per con si al alla nel nella ha hanno da dal "
    "sono stato stata non più a ai tra fra anche come ma ed ad dopo suo sua due anni questo questa dell",
    "pt": "o a os as de do da dos das um uma e é em que com por para se no na nos nas ao à foi foram não mais tem seu sua "
    "pelo pela entre desde sem mas também este esta quando até já dois anos",
}
# These look like marks and are none: what came sooner, later or just as planned did come, and what was found, shown or
# decided is not merely somebody's words.
NO_MARKS: Mapping[str, str] = {
    "en": r"""
        (?:than|as) (?:\w+ ){0,4}?(?:planned|expected|forecast|predicted|promised|feared|hoped|thought|scheduled|proposed)
        (?<!not )(?<!never )(?<!cannot )(?<!n't )(?:found|finds?|show\w*|rul\w+|confirm\w*|announc\w*|reveal\w*|prov\w+)(?: \w+){0,4} that
        (?<!not )(?<!never )(?<!cannot )(?<!n't )(?:discover\w*|decided|figures|data)(?: \w+){0,4} that
        """,
    "de": r"""
        (?:als|wie) (?:\w+ ){0,2}?(?:geplant|erwartet|befürchtet|gehofft|vorgesehen|angekündigt)
        (?<!nicht )(?:zeig\w*|ergab\w*|ergeben|bestätig\w*|entsch\w+|fand\w*|fest|bewies\w*|bewiesen),? dass
        """,
    "fr": r"""
        (?:que|comme) (?:\w+ ){0,2}?(?:prévue?s?|annoncé|redouté|espéré)
        (?<!pas )(?:montr\w*|confirm\w*|annonc\w*|révél\w*|conclu\w*|établi\w*|décid\w*|prouv\w*|constat\w*)(?: \w+){0,3} que
        (?<!pas )(?:montr\w*|confirm\w*|annonc\w*|révél\w*|conclu\w*|établi\w*|décid\w*|prouv\w*|constat\w*)(?: \w+){0,3} qu'\w+
        """,
    "es": r"""
        (?:de lo|que lo|como) (?:\w+ )?(?:previsto|esperado)
        (?<!no ha )(?<!no han )(?:demostr\w*|mostr\w*|confirm\w*|anunci\w*|revel\w*|concluy\w*|decid\w*|constat\w*)(?: \w+){0,3} que
        """,
    "it": r"""
        (?:del|come) (?:previsto|atteso|temuto)
        (?<!non ha )(?<!non hanno )(?:dimostra\w*|mostra\w*|conferma\w*|annuncia\w*|rivela\w*|concluso|deciso|constata\w*)(?: \w+){0,3} che
        """,
    "pt": r"""
        (?:do que o|do|como|que o) (?:previsto|esperado)
        (?<!não )(?:demonstr\w*|mostr\w*|confirm\w*|anunci\w*|revel\w*|conclu\w*|decid\w*|constat\w*)(?: \w+){0,3} que
        """,
}
# Languages whose marks are not known here, but whose small words look like those of one that is.
OTHER_SMALL_WORDS: Mapping[str, str] = {
    "nl": "de het een van en in is op met dat die voor niet zijn aan door naar heeft hebben werd worden te bij ook er",
    "scandinavian": "och att det som på är av för med den inte til ikke og en et i de var har om till fra från ett blev",
    "pl": "w i na z że się do jest nie od przez za po o dla został został",
    "ro": "și în la cu este pe din nu că de a o un care au fost pentru",
    "ca": "els amb per la el de i que en un una les del al ha dels",
    "tr": "ve bir bu da de için ile olarak çok daha",
}
