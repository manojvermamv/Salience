"""Words that show where a sentence ends, whether it stands alone, and what it is about."""

from __future__ import annotations

# With small or large letters. They stand before a name, so none of them ends a sentence.
TITLES = frozenset(
    "Mr Mrs Ms Mx Dr Dres Prof Assoc Gen Maj Adm Col Lt Sgt Capt Cmdr Comdr Cpl Pvt Brig Supt Insp Atty Ald Amb Det "
    "Dir Ofc Ret Sen Sens Rep Reps Gov Govs Sec Asst Assemb Messrs Rev Hon Pres Cllr St Ste Sta Mt Ft Wm Esq Vols "
    "Hr Hrn Fr Dipl Ing Bgm Staatssekr Hptm Min Ehem Verst Mag Sr Sra Srta Dra Gral Lic Arq Cnel Gob Sgto Dña "
    "Pdte Hnos Bco Uds Ud Pte Mme MM Mlle Mgr Me Pr Cdt Éts Ets Exmo Exma Eng Dep Cel Des Profa Ver Pe Sig Sigg "
    "Dott Avv On Geom Rag Mons Cav Arch Comm Card Fam Gent Spett Egr Ill.mo F.lli Dott.ssa".lower().split()
)
# These can also end one. In other letters than here, "ill" and "sun", they can be ordinary words too.
SHORT_FORMS = frozenset(
    "Jr Inc Corp Co Cos Ltd Bros Univ Dept Ave Blvd Rd Mfg Intl Natl Assn Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct "
    "Nov Dec Mon Tue Tues Wed Thu Thurs Fri Sat Sun Ala Ariz Ark Calif Colo Conn Del Fla Ga Ill Ind Kan Ky La Mass "
    "Md Mich Minn Miss Mo Mont Neb Nev Okla Ore Pa Tenn Tex Va Vt Wash Wis Wyo al approx cf dept est etc excl govt "
    "incl pp vs vers Abt Hrsg Mio Mrd Tsd Std bspw bzgl bzw ca einschl evtl exkl gem gesetzl ggf inkl insb jew lt "
    "max mind mtl min sog staatl städt ugs usw vgl zzgl zzt Jh Jhdt Avda Cía EE UU aprox ej Cie av env éd ex tél "
    "réf Cia Ltda ecc es entspr versch durchschn öffentl wissensch landwirtsch Commr Admin".split()
)
# Months. After a number, "5 de out." and "3 ago." are no other words.
MONTHS = frozenset(
    "ene janv gen feb fev févr mar abr apr avr may mai mag jun giu jul juil lug ago set sep sept out oct ott okt nov "
    "dez dic déc".split()
)
# These only before a number: "art. 5" and "sec. XIX", but not "modern art. The museum". With small or large letters.
BEFORE_A_NUMBER = frozenset(
    "No Nos Nr Nº Nrs Art Arts Abs Abb Kap Ziff Rn Tab Vol Chap Cap Fig Figs Pág Págs Pag Pagg Núm Núms Sec Séc Ch Bd "
    "Réf Vers P PP S".lower().split()
)
# Titles and short forms that are ordinary words too, when they have a small letter: "the card." and "card. Rossi".
WORDS_TOO = frozenset(
    "on me des sens card arch col rep reps vols ver sta gent fam comm mons min sec mag ret det dir pe es est ex gem "
    "mind".split()
)
# One of these shows that a text is German, where "3." is a rank: "am 3. Januar", "einen 3. Platz".
GERMAN_WORDS = frozenset("der Der und im Im ist dass nicht ein eine wird".split())
# Names that end in a mark.
NAMES_WITH_MARK = frozenset("Yahoo Yum Jeopardy Joomla Kahoot Which Guess".split())
# Short words with a capital that are no short forms, so a stop after them ends a sentence.
SHORT_WORDS = frozenset(
    "AI EU UK US UN USA NASA NATO TV PC CEO CFO CTO IPO GPU CPU App Web May June July Iran Iraq Asia Ohio "
    "Iowa Utah York Rome Oslo Bonn Meta Intel Sony Arm Ford Mars Euro Jahr Welt Land Yes Now War Law Act "
    "China Japan KI UE OMS".split()
)
# The most common words of up to five letters. A stop after one of them ends a sentence. With a capital, a word may be
# part of a name instead, as in "Toys R Us".
COMMON_WORDS = frozenset(
    # English
    "it is was are be been being has had have do did does done go goes went gone get gets got see sees seen saw say "
    "says said sold told made make makes take takes took taken give gives gave given come comes came know knows knew "
    "known think want wants need needs use used uses work works call calls find finds found keep keeps kept left "
    "leave lose lost win wins won pay pays paid send sent sell buy buys built build hold holds held lead led meet met "
    "read reads run runs ran rise rises rose fall falls fell grow grows grew cut hit let put set show shows shown "
    "start stop stops end ends ended open opens close move moves live lives lived die died help helps ask asked try "
    "tried seem turn talk talks look looks play wait stay stays speak spoke year years day days week weeks month hour "
    "hours time times today now then ago soon late later early once again ever never yet still also too so well much "
    "many more most less least few some any all none both each else other same such only just very even away back man "
    "men woman women child boy girl team staff group firm firms bank banks state court case cases law laws rule rules "
    "plan plans deal deals trade price cost costs money cash debt tax taxes fund funds share stock sale sales goods "
    "job jobs home homes house room city town area land water food fire war peace army world place side part parts "
    "way ways thing fact idea word words name names list line lines page pages book books news story film music game "
    "games site sites data tool tools code phone car cars road train plane ship power oil gas coal heat light air sea "
    "rain snow night life death body head hand hands heart blood eyes face care risk risks harm hope fear drug drugs "
    "here there where when why how what who this that these those him her them us me you his hers mine ours its in on "
    "at to of for from with by up down out off over near about above after under into good bad best worst big small "
    "large long short high low new old young full free true false right wrong real safe hard easy clear fair ready "
    "alone alive dead rich poor cheap dark hot cold red blue green white black first last next one two three four "
    "five six seven eight nine ten half third euro euros pound cents north south east west local model vote votes "
    "party claim offer value level rate rates size type kind form loss gain gains as an and or not no yes own far "
    "past path test tests task tasks step steps door box round clean added noted based input brain file basis chip "
    "chips "
    # German
    "ist sind war waren wird wurde hat haben hatte sein kann will soll muss darf mehr nicht auch noch schon nur sehr "
    "viel viele Jahr Jahre Tag Tage Zeit Geld Land Welt Stadt Haus Leben Tod Frau Mann Kind Leute Teil Teile Ende "
    "Recht Kraft Weg Wege Sache Fall Fälle Frage Preis Markt Firma Werk Auto Autos gut gute neu neue alt groß klein "
    "hoch lang kurz spät früh bald heute dann hier dort da zu an auf aus bei mit nach vor von über unter um ein eine "
    "er sie es wir ihr ihm ihn uns euch mich dich sich das dies diese alle allem etwas los fest weit statt gibt geht "
    "geben gehen steht macht sagt sagte tut tun Euro Text Bild Wort Worte Krieg ab habe heißt kommt läuft sitzt prüft "
    "sehen Mut Blick "
    # French
    "est sont été était fait faire dit plus pas bien très aussi ici là où ans année jour jours mois temps vie mort "
    "pays ville monde gens homme femme fille fils loi lois prix eau terre paix état fin cas lieu lieux reste nom mot "
    "mots cela ça lui elle elles eux nous vous tout tous toute rien autre même peu trop moins tard tôt hier ainsi "
    "donc sûr vrai faux bon bonne petit grand deux trois cinq sept huit dix cent mille route école usine soir matin "
    "nuit avant après entre avec sans sous sur dans pour non oui "
    # Spanish
    "es son era fue ser está están hay ha han más muy así aquí allí hoy ayer año años día días mes meses hora horas "
    "vida mundo país casa calle gente mujer hijo hijos agua ley leyes caso casos parte lugar final todo todos nada "
    "algo otro otra otros mismo nuevo nueva bueno malo mejor peor menos tanto poco solo sola tarde noche antes luego "
    "ahora nunca dos tres seis siete ocho nueve diez cien uno una él ella ellos ellas eso esto ese esa sí hecho "
    "dicho dijo red datos venta lejos mano claro cero demás haga "
    # Portuguese
    "é são foi estão há muito bem assim aqui ali hoje ontem ano anos dia dias mês hora vida rua filho água lei leis "
    "tudo outro outra novo nova bom boa mau pior pouco só noite agora dois duas três sete oito nove dez cem um uma "
    "ele ela eles elas isso isto sim não já feito disse rede dados reais venda "
    # Italian
    "è sono era stato stata ha hanno fa fatto detto più molto bene così qui lì oggi ieri anno anni mese mesi ora ore "
    "vita mondo paese casa via gente donna donne uomo figli acqua legge caso casi parte luogo fine tutto tutti tutte "
    "nulla altro altra altri altre nuovo nuova buono male meno poco solo tardi notte prima dopo mai due tre sei sette "
    "otto nove dieci cento mille uno lei loro ciò sì già rete dati".split()
)
# After a short form, only one of these surely begins a new sentence: "Acme Inc. The price" but not "Dr. Ruiz".
STARTERS = frozenset(
    "The A An It He She They We This That These Those There In On At By For From With If When While As But And Its "
    "Their His Her However Meanwhile".split()
)
# By language, first words (or first two, joined by "_") that need the sentence before them, or one who speaks.
POINTS_BACK = {
    language: frozenset(words.replace("_", " ") for words in listed.split())
    for language, listed in {
        "en": "it its it's this that that's these those he he's his she she's her hers they they're their "
        "theirs them such i we we're our ours us my you your both another others and or but nor so yet "
        "also then thus hence therefore however meanwhile instead still moreover furthermore additionally "
        "besides otherwise nevertheless nonetheless similarly likewise consequently accordingly here "
        "neither there, the_latter the_former one_of_them one_of_these one_of_those some_of_them "
        "both_of_them most_of_them many_of_them all_of_them none_of_them much_of_it most_of_it some_of_it all_of_it "
        "part_of_it none_of_it because_of_this because_of_that if_so if_not even_so not_only the_same_is "
        "the_same_was the_same_goes as_a_result for_example for_instance in_contrast by_contrast "
        "in_addition in_response at_the_time on_the_contrary",
        "es": "él ella ello ellos ellas esto esta este estos estas eso esa ese esos esas aquel aquella aquello "
        "aquellos aquellas su sus suyo le les yo nosotros nosotras nuestro nuestra nuestros nuestras mi "
        "mis tú usted ustedes ambos ambas otro otra otros otras tal tales dicho dicha dichos dichas y e o "
        "u ni pero sino también tampoco además entonces así asimismo pues aquí allí por_eso por_ello "
        "por_tanto por_lo sin_embargo no_obstante en_cambio mientras_tanto es son era eran fue fueron "
        "por_ejemplo como_resultado en_consecuencia uno_de_ellos una_de_ellas ninguno_de_ellos si_es_así "
        "lo_mismo a_pesar_de_ello",
        "fr": "il ils elle elles lui eux ce c' cet cette ces cela ceci ça celui celle ceux celles son sa ses "
        "leur leurs je j' nous notre nos mon ma mes tu vous votre vos autre autres d'autres tel telle "
        "tels telles et ou mais donc or ni car cependant toutefois pourtant néanmoins ainsi aussi alors "
        "ensuite puis également d'ailleurs ici là en_revanche en_effet en_outre de_plus du_coup "
        "par_ailleurs par_conséquent au_contraire par_exemple l'un_d'eux l'un_d'entre l'une_d'elles "
        "aucun_d'eux ce_dernier cette_dernière",
        "de": "er sie es ihm ihn ihr ihre ihrem ihren ihrer ihnen sein seine seinem seinen seiner dies diese "
        "diesem diesen dieser dieses jene jener jenes solche solcher solches beide andere ich wir unser "
        "unsere unseren mein meine du und oder aber doch jedoch sondern denn auch so somit dann danach "
        "außerdem zudem dabei dadurch dafür dagegen daher damit darum davon dazu deshalb deswegen "
        "trotzdem dennoch allerdings hingegen stattdessen ebenso gleichzeitig hier dort letzterer "
        "letztere letzteres ersterer erstere ersteres dasselbe derselbe dieselbe infolgedessen "
        "zum_beispiel im_gegensatz einer_von_ihnen eine_von_ihnen keiner_von_ihnen das_gleiche "
        # "Das" alone is also "the".
        "das_ist das_sind das_war das_waren das_wird das_hat das_hatte das_kann das_soll das_sei "
        "das_bedeutet das_heißt das_zeigt das_macht das_gilt das_liegt das_sagte das_teilte",
        "pt": "ele ela eles elas isto isso aquilo este esta estes estas esse essa esses essas aquele aquela aqueles "
        "aquelas seu sua seus suas dele dela eu nós nosso nossa nossos nossas meu minha você vocês ambos ambas outro "
        "outra outros outras tal tais e ou nem mas porém contudo todavia entretanto também então assim portanto pois "
        "aqui ali além_disso no_entanto por_isso enquanto_isso é são era eram foi foram por_exemplo como_resultado "
        "um_deles uma_delas nenhum_deles o_mesmo a_mesma",
        "it": "lui lei egli ella esso essa essi esse loro questo questa questi queste quest' quello quella "
        "quelli quelle quell' ciò suo sua suoi sue io noi nostro nostra nostri nostre mio mia voi "
        "entrambi entrambe altro altra altri altre tale tali e ed o oppure né ma però tuttavia anche "
        "inoltre quindi dunque così allora poi infatti perciò pertanto qui lì è sono era erano "
        "per_esempio ad_esempio di_conseguenza uno_di_loro una_di_loro nessuno_di_loro "
        "lo_stesso la_stessa",
    }.items()
}

# English only. Words that are a sentence's verb wherever they stand.
VERBS = frozenset(
    "is are was were am has have had does did do will would can cannot could may might must should shall said says "
    "told rose fell grew took gave became began won lost got went came saw kept met spent ran wrote brought thought "
    "knew drew drove flew broke chose spoke stood sought taught caught fought threw wore froze stole swore sank "
    "shrank sprang makes sells buys builds allows provides includes unveils announces introduces expects lets keeps "
    "brings comes goes holds means remains becomes rises falls grows reaches requires argues warns believes thinks "
    "knows wants gives takes gets begins continues delivers relies depends creates develops joins follows competes "
    "adds helps tells contains contain involves involve seeks seek represents represent maintains maintain carries "
    "wears remembers explains describes suggests believe expect allow provide include require announce continue "
    "become remain".split()
)
# These are also said of a thing ("a chip built for phones"), so what follows them counts.
VERBS_OR_DESCRIPTIONS = frozenset(
    "made built bought sold led held found left paid sent seen given known shown".split()
)
# These are also names of things ("a report", "the use"), so what comes before them counts.
VERBS_OR_NAMES = frozenset(
    "run runs make use uses need needs plan plans offer offers support supports help show shows showed give take get "
    "keep work works cost costs sell buy build hold mean report reports launch launches release releases claim claims "
    "hope hopes aim aims call calls mark marks move moves turn turns start starts end ends open opens close closes "
    "face faces cover covers power powers process processes design designs combine combines perform performs handle "
    "handles cut cuts hit hits set sets put puts beat beats lead leads read reads draw draws bring come go let want "
    "say think know see tell reach rise fall grow join follow compete add rely depend create develop deliver treat "
    "treats target targets matter matters account accounts extend extends highlight highlights feature features track "
    "tracks block blocks generate generates live lives stay stays".split()
)
BEFORE_A_NAME = frozenset(
    "a an the to of for in on at by with from its their his her our your my this that these those which who new no "
    "any each every some more".split()
)
# "Called for" is said of someone who does it; "designed for" of a thing.
DONE_FOR = frozenset("called asked paid applied opted looked waited searched voted pushed accounted".split())
NOT_PAST = frozenset(
    "need speed seed feed breed bleed deed weed indeed hundred red bed shed sacred based limited advanced aged "
    "related so-called exceed proceed succeed embed".split()
)

# Words too common to say what a sentence is about.
SMALL_WORDS = frozenset(
    "a an the and or but nor of for in on to with at by from as than then so if when while that this these those it "
    "its he his she her they their them we our us i my you your who whom whose which what where why how is are was "
    "were be been being am has have had do does did will would can could may might must should shall not no said say "
    "says also more most very just into over under about after before between during through up down out off there "
    "here all any each every some such only own same other new".split()
)
