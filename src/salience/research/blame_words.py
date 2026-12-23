"""Words that tell whether a statement blames somebody, in six languages.

- `WRONGS`: beginnings of words for what is unlawful, dishonest, harmful or shameful, and for being called to account.
  With a stop it is a whole word, as "rob." is not in "robot". `WRONG_PHRASES` are those that need more than one word.
- `HARMS`: beginnings of words for harm that also comes from a storm, a flood or an illness, and those are `NATURE`.
  `LESS` are beginnings of words for making it less.
- `HARMLESS`: beginnings of verbs for what anybody may do. This list decides the most: a verb that is not in it is
  taken for blame. So leave out a verb that can also describe a wrong ("let", "kept", "invented", "recorded").
- `VERBS`: how the language shows that a word is a verb, for finding those that are in no list. The verb is the group,
  or all of it.
- `NO_VERBS`: words that look like one and are none.
- `IS`: words for being and having, which are harmless beside a figure or a comparison.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

Words = Mapping[str, tuple[str, ...]]


def _words(listed: Mapping[str, str]) -> Words:
    return {language: tuple(words.split()) for language, words in listed.items()}


def _shapes(listed: Mapping[str, str]) -> Mapping[str, re.Pattern[str]]:
    return {language: re.compile(rf"(?<!\w)(?:{shape})(?!\w)", re.VERBOSE) for language, shape in listed.items()}


WRONGS = _words(
    {
        "en": "brib corrupt fraud defraud embezzl steal stole theft thief thiev robb launder forged forger "
        "forging falsif fake faking fabricat cheat lied liar lying deceiv deceit decept mislead misled "
        "conceal hidden hiding withh abus harass assault beaten beating attack murder shoot stabb rape "
        "raping rapist molest grop threat blackmail extort smuggl traffick spied spying hack leak pollut "
        "contaminat poison dump spill plagiar copied copying pirat infring violat breach evad dodg exploit "
        "underpa unpaid discriminat racis sexis insult bully bulli neglect negligen ignor fail bungl botch "
        "misus mismanag misconduct misappropriat scandal illegal unlawful illicit unlicensed unauthor "
        "undeclared banned doping drunk reckless unsafe danger defect fault flaw spoiled rotten recall "
        "apolog admit confess plead convict sentenc jail prison imprison guilt fined fines penal punish "
        "sanction suspend dismiss sack fired oust expel disqualif resign disgrace shame tamper rigged "
        "rigging manipulat sabotag wrong crim offen accus alleg suspect suspic indict prosecut lawsuit "
        "investigat inquir probe arrest detain custody complain denied denies deny victim slave tortur "
        "strangl loot plunder vandal trespass bankrupt insolv layoff evict censor silenc protest blam warn "
        "rob. robs. hid. hides. hit. hits. sued sues. suing court. courts. trial. charged broke. broken "
        "critic. critics. criticis criticiz secret. secrets. secretly shot. shots.",
        "de": "bestech bestoch schmiergeld korrupt betrug betrüg betrog stehl gestohl dieb raub geraubt "
        "unterschlag unterschlug veruntreu wäscht geldwäsche fälsch gefälsch verfälsch lüg gelogen belog "
        "täusch getäusch irreführ verheimlich verschwieg verschweig vertusch versteck missbrauch misshandel "
        "belästig schlug schläg geschlagen prügel verprügel angriff angegriff ermord mord erschoss erschieß "
        "vergewalt bedroh droh erpress schmuggel geschmuggel spitzel ausspäh bespitzel hack verseuch "
        "vergift verschmutz verunreinig verstieß verstoß verstoßen verletzte brach gebrochen hinterzog "
        "hinterzieh ausbeut ausgebeut diskriminier rassis sexis beleidig vernachlässig fahrlässig ignorier "
        "versäum versagt pfusch skandal illegal unerlaubt verboten doping betrunken gefährlich mangelhaft "
        "mangel defekt fehler verdorben rückruf zurückruf zurückgeruf entschuldig gestand gesteh gestanden "
        "geständ zugegeb räumt verurteil urteil gefängnis haft inhaftier schuld geldstrafe strafe bestraf "
        "buße sperr gesperrt entlass entließ gefeuert kündig rücktritt zurückgetret blam heimlich geheim "
        "manipulier unrecht verbrech krimin vergehen beschuldig vorwurf vorwürf vorgeworf verdächt verdacht "
        "mutmaß angeklag anklag klag verklag gericht prozess ermittel untersuch razzia festgenomm verhaft "
        "bestreit bestritt opfer folter plünder insolven pleite zensier kritik kritis warn protest log. "
        "ruft. trat. stahl. stahlen überfall überfiel",
        "fr": "corromp corrup pot-de-vin pots-de-vin fraud escro volé volée volés volées voleur vole détourn "
        "blanchi falsifi fausse trich menti ment menteur mensong tromp trompé dissimul cach occult abus "
        "harcel harcèl agress frapp battu attaqu assassin meurtr violé menac chantage extorqu trafic "
        "trafiqu espionn pirat fuite pollu empoisonn intoxiqu déversé plagi copié copi enfrein enfreint "
        "infraction exploité discrimin racis sexis insult négli ignor échou bâcl scandal illéga illicit "
        "interdi dopage dopé danger défectu défaut avarié rappel excus avou reconnu condamn prison détenu "
        "coupable amende sanction puni suspend licenci renvoy limog démission exclu radié honte manipul "
        "sabot crim délit accus soupçon suspect inculp poursui procès tribunal justice enquêt perquisi "
        "arrêt interpell plainte dément victim tortur pill faillite censur critiqu avert protest vol. vols. "
        "nie. nié. nient. viré. virée. ivre. tort. torts. faux. violée violeur secret secrèt",
        "es": "soborn corrup corromp mordida fraud estaf ladr hurt malvers desvi desfalc blanque falsific fals "
        "tramp mentir mentiros engañ ocult escond encubr abus acos agred agresión golpe atac asesin homicid "
        "violó amenaz chantaj extorsion contraband trafic espi hacke filtr contamin envenen intoxic verti "
        "plagi copi infring infracc incumpl vulner evad explot discrimin racis machis insult neglig ignor "
        "fracas escándal ilegal ilícit prohib dopaj ebri borrach peligr defect averiad podrid retir disculp "
        "admit confes conden cárcel prisión culpa multa sancion castig suspend despid despidi destitu dimit "
        "expuls vergüenz secret manipul sabote crim delit acus sospech imput proces juicio juzg tribunal "
        "querell denunci investig deten detuv arrest nieg víctim tortur saque quiebra censur advert protest "
        "robó robar robad robaron roba. mintió mintieron violar violaci violador cesó cesad pegó pegar "
        "pega. falló fallo. falla. negó negar negaron preso. presa. presos. presas. demandó demandad "
        "demandaron critic",
        "it": "corrott corruz corromp mazzett tangent frod truff ladr furt sottra appropri falsific fals barat "
        "mentit bugi ingann nascond nascost occult abus molest aggred aggress picchi colpit colpì attacc "
        "assassin omicid stupr minacc ricatt estor contrabband hacker inquin avvelen intossic sversa plagi "
        "copia infrang infrant violat violò evas evade sfrutt discrimin razzis sessis insult negligen "
        "trascur ignor fallit fallì scandal illegal illecit abusiv vietat doping ubriac pericol difett "
        "guast avariat richiam scus ammess ammis ammett confess condann carcer prigion detenu colpevol "
        "multat sanzion punit sospes licenzi cacciat dimess dimission espuls radiat vergogn segret manipol "
        "sabot crimin delitt accus sospett indaga indagin imputat tribunal giudiz querel denunc perquis "
        "arrest smentit vittim tortur saccheg bancarott censur critic avvert protest rubato rubò rubar "
        "ruba. rubano mentì mentiv violato nega. negato negò negano reato. reati. multa. multe. multato "
        "colpa. processo. processi. processat riciclagg trafficant fermat",
        "pt": "suborn corrup corromp propina fraud burl roub ladr furt desvi desfalc falsific fals trapac menti "
        "engan escond ocult encobr abus assedi agred agress espanc ataca atac assassin homicíd viol ameaç "
        "chantag extors contraband trafic espi hacke polu envenen intoxic plagi copi infring infraç incumpr "
        "descumpr soneg explor discrimin racis machis insult neglig ignor falh escândal ilegal ilícit proib "
        "doping bêbad perig defeit avariad estragad recolh desculp admiti confess conden cadeia prisão "
        "culpa multa sancion puni suspen demit despedi destitu afast renunci expuls vergonh secret manipul "
        "sabot crim delit acus suspeit indici julg tribunal queix denunci investig inquérit buscas deti "
        "detid negou vítim tortur saque falênci censur critic advert protest lavagem preso. presa. presos. "
        "presas. prisões nega. negam bateu bater. mentiu mentir mentira processo. processos. processad "
        "processou vazou vazament",
    }
)
WRONG_PHRASES = _shapes(
    {
        "en": r"""without \s (?:\w+ \s)? (?:permi\w+|consent|licen[cs]\w*|telling|asking|informing|warning|approval|insurance
            |contracts?|paying|authori\w+|knowledge|reason|cause) | on \s trial | charges \s (?:of|against)
            | (?:customer|user|patient|client|passenger|employee|staff|pupil|child|children|reader|worker)s?'?s? \s
            (?:\w+ \s)? (?:data|details|files|records|conversations|messages|calls|letters|photos|passwords)""",
        "de": r"""ohne \s (?:\w+ \s)? (?:genehmigung|erlaubnis|zustimmung|einwilligung|lizenz|wissen|zulassung|versicherung
            |vertrag|grund) | (?:kunden|nutzer|patienten|mitarbeiter)daten
            | daten \s (?:\w+ \s){0,2} (?:kunden|nutzer\w*|patienten|mitarbeiter\w*|kinder\w*)""",
        "fr": r"""sans \s (?:\w+ \s)? (?:permis|autorisation|accord|consentement|licence|prévenir|contrat|payer|assurance
            |raison|motif) | garde \s à \s vue | mise? \s en \s (?:examen|cause)
            | données \s (?:\w+ \s){0,2} (?:clients?|utilisateurs?|patients?|salariés?|enfants?)""",
        "es": r"""sin \s (?:\w+ \s)? (?:permiso|autorización|consentimiento|licencia|contrato|avisar|pagar|seguro|motivo)
            | datos \s (?:\w+ \s){0,2} (?:clientes?|usuarios?|pacientes?|empleados?|niños?)""",
        "it": r"""senza \s (?:\w+ \s)? (?:permesso|autorizzazione|consenso|licenza|contratto|avvisare|pagare|motivo)
            | dati \s (?:\w+ \s){0,2} (?:clienti|utenti|pazienti|dipendenti|bambini)""",
        "pt": r"""sem \s (?:\w+ \s)? (?:licença|autorização|consentimento|contrato|avisar|pagar|seguro|motivo)
            | dados \s (?:\w+ \s){0,2} (?:clientes?|utilizadores|usuários|pacientes?|funcionários|crianças)""",
    }
)
HARMS = _words(
    {
        "en": "kill died dead death deadly destroy damag injur wound hurt harm devastat flatten sweep swept tore "
        "torn uproot strike struck collaps burn burned burnt flood ruin wreck die. dies. dying left.",
        "de": "töt getötet starb sterb gestorb zerstör beschädig schaden verletz verwüst riss gerissen "
        "fortgerissen stürz eingestürzt brannt verbrannt überflut überschwemm hinterließ hinterlass tot. "
        "tote. toten. toter. ums.",
        "fr": "tué tuée tués tuer mort morts morte décéd détrui endommag bless ravag dévast emport arrach effondr "
        "brûl inond laiss",
        "es": "mató muert muri destru destroz dañ herid heri arras devast arranc derrumb quem inund sacudi matar "
        "mata. matan. mataron murier dejó dejaron",
        "it": "uccis ucci mort distru dannegg ferit devast travol sradic croll bruci allag lasciat inond",
        "pt": "mort morr destru danific ferid feri arras devast arranc derrub desab queim inund matou matar mata. "
        "mataram deixou deixaram",
    }
)
NATURE = _words(
    {
        "en": "storm flood earthquake quake tremor tornado hurricane cyclone typhoon blizzard heatwave drought "
        "lightning avalanche landslide mudslide wildfire volcano eruption tsunami virus bacteri epidemic "
        "pandemic influenza malaria cancer frost snow hail. rain. rains. gale. flu.",
        "de": "sturm sturmflut unwetter flut hochwasser überschwemmung erdbeben beben tornado orkan hurrikan gewitter "
        "hitzewelle dürre blitz lawine erdrutsch waldbrand vulkan tsunami virus bakteri epidemie pandemie "
        "grippe malaria krebs frost hagel regen schnee",
        "fr": "tempête orage inondation séisme tremblement tornade ouragan cyclone canicule sécheresse foudre "
        "avalanche glissement incendie volcan éruption tsunami virus bactéri épidémie pandémie grippe "
        "paludisme cancer grêle pluie neige crue. crues. gel.",
        "es": "tormenta temporal inundaci riada terremoto seísmo sismo tornado huracán ciclón sequía avalancha "
        "deslizamiento incendio volcán erupción tsunami virus bacteri epidemia pandemia gripe malaria "
        "cáncer helada granizo lluvia nieve ola. rayo. rayos. alud.",
        "it": "tempesta temporale alluvione terremoto sisma scossa tornado uragano ciclone ondata siccità fulmine "
        "valanga frana incendio vulcano eruzione tsunami virus batteri epidemia pandemia influenza malaria "
        "cancro grandine pioggia neve gelo.",
        "pt": "tempestade temporal enchente inundaç terramoto terremoto sismo tornado furacão ciclone avalanche "
        "deslizamento incêndio vulcão erupção tsunami vírus bactéri epidemia pandemia gripe malária dengue "
        "cancro câncer geada granizo chuva neve onda. raio. raios. seca. cheia. cheias.",
    }
)
LESS = _words(
    {
        "en": "halv reduc lower prevent fewer drop fell fall declin sank treat protect sav less. cure. cured "
        "cures.",
        "de": "halbier verringer senk gesenkt verhinder weniger sank gesunken rückgang heil schütz rett",
        "fr": "réduit réduis divis baiss diminu évit prév moins guéri protég sauv soign",
        "es": "redu baj disminu evit previn prevén menos cura proteg salv trat",
        "it": "ridot ridu dimezz abbass diminu evit previen meno cura prote salv",
        "pt": "redu baix diminu evit prev menos cura proteg salv trat",
    }
)
HARMLESS = _words(
    {
        "en": "sell sold buy bought open reopen launch unveil build built rebuil employ hire recruit cost measur "
        "weigh last won win score grow grew grown rise rose risen climb increas doubl tripl quadrupl fall "
        "fell fallen drop declin shrank shrunk halv reduc lower improv reach receiv award publish releas "
        "present show shown find found discover develop design produc manufactur plant restor renovat "
        "repair replac switch mov travel fly flew flown land sail arriv depart start began begin begun "
        "finish complet end ended close shut join merg sign agree vote elect appoint nam becam becom lead "
        "leads led play sing sang perform writ wrote translat draw paint exhibit contain hold holds seat "
        "hous host live lives lived work works worked suppl provid deliver offer support help protect sav "
        "treat recogni detect count need requir invest rais earn export import expect plan intend celebrat "
        "visit attract welcom teach taught study studied train learn learnt cross connect link carry carri "
        "store generat extend expand double lies stands stood belong own owns owned stretch cover covers "
        "covered rank top topped broadcast stream announc report estimat forecast predict call called base "
        "based aged locat schedul creat married born return retir swim swam ran runs row photograph add "
        "adds added serv heat cool power light print cook bake brew harvest approv adopt pass passes backed "
        "fund donat beat equal exceed want wants spend spends spent speak spoke spoken records. test handl "
        "ship compar order confirm stop reject",
        "de": "verkauf kauf gekauft kost eröffn öffn geöffnet wiedereröffn bau gebaut errichte beschäftig miss "
        "misst wieg dauer gewinn gewann gewonnen siegt wachs wuchs gewachsen steig stieg gestiegen sink "
        "sank gesunken fiel fällt gefallen verdoppel verdreifach halbier verringer senk gesenkt erhöh "
        "verbesser erreich erhielt erhält erhalten bekam bekomm veröffentlich erschein erschien erschienen "
        "zeig gezeigt stellt vorgestellt entdeck entwickel produzier herstell stellt pflanz gepflanzt "
        "sanier renovier reparier ersetz tausch zog zieht umgezogen reis fuhr fährt fahr flog flieg landet "
        "gelandet startet gestartet begann beginn begonnen ende endet geendet schließt schloss geschlossen "
        "fusionier unterschr unterzeichn einigt geeinigt stimm gestimmt wähl gewählt ernann ernennt wurde "
        "wird übernahm übernimm übernomm leit geleitet spiel gespielt sing sang gesungen dirigier schrieb "
        "schreib geschrieb übersetz malt gemalt fasst umfass enthält wohn gewohnt leb gelebt arbeit "
        "gearbeitet beliefer liefer geliefert versorg biet bot geboten unterstütz hilf half geholfen schütz "
        "geschützt rett gerettet erkenn erkannt braucht benötig investier verdien exportier importier plan "
        "geplant will hoff feier gefeiert besuch empfing empfäng lern gelernt lehr verbind verbund trägt "
        "trug getragen speicher erzeug läuft lief gelaufen schwamm geschwomm liegt lag steht stand gehört "
        "kündigt angekündigt schätz rechnet zähl gezählt heirat geboren kehrt fügt druck koch back geerntet "
        "ernte beschloss beschließ beschlossen genehmig sendet gesendet gibt kommt kam gekommen bleibt "
        "blieb geblieben",
        "fr": "vend vendu achet acheté ouv ouvert rouv lanc construi bât emploi embauch recrut coût mesur pès pes "
        "dur gagn remport grandi augment progress mont grimp doubl tripl baiss chut recul diminu rédui "
        "amélior attein atteint reçoi reçu obten obtien obtenu publi paraî paru présent montr trouv découvr "
        "découvert développ conçu conçoi produi fabriqu plant restaur rénov répar rempla déménag voyag vol "
        "volera atterri décoll arriv part parti commenc début fini termin achev ferm fusionn sign vot élu "
        "élir nomm devien devenu devenue dirig jou chant écri écrit tradui traduit dessin peint expos "
        "contien compt accueill accueil héberg habit viv vécu travaill fourni livr offr propos soutien "
        "soutenu aid protég sauv soign reconn détect besoin invest gagn export import prévoi prévu envisag "
        "espèr célébr visit attir enseign étudi appren relie reli travers transport stock produi charg "
        "étend agrand appartien couvr couvert annonc estim cré marié né née nés retourn cour couru nag "
        "photographi enregistr ajout serv chauff imprim cuisin cuit récolt approuv adopt finance don perd "
        "perdu passe",
        "es": "vend compr abr abiert reabr inaugur lanz constru emple contrat cuest cost mid pes dur gan venc "
        "marc crec aument sub duplic triplic baj ca cay disminu redu mejor alcanz lleg recib obtuv obten "
        "public present mostr encontr hall descubr descubiert desarroll diseñ produ produj fabric plant "
        "restaur renov repar sustitu reemplaz cambi mud viaj vol aterriz despeg empez comenz comienz termin "
        "acab cerr cierr fusion firm acord vot elig elegid nombr convirt dirig jug cant toc escrib escrit "
        "tradu dibuj pint expon expus contien contuv acog albergu viv trabaj sumin entreg ofrec ofreci apoy "
        "ayud proteg salv trat reconoc detect necesit inver gan export import prev planea esper celebr "
        "visit atra atraj recibi enseñ estudi aprend conect un une transport almacen gener carg amplí ampli "
        "perten cubr anunci estim cre cas nac regres corr nad fotografi grab añad sirv sirvi calient imprim "
        "cocin cosech aprob adopt financi don perd estren mov movi tendr reun",
        "it": "vend compr apr apert riapr inaugur lanci costru impieg assum assunt cost misur pes dur vin vinc "
        "vint segn cresc cresciut aument sal salit raddopp triplic cal scend sces diminu ridu ridott "
        "miglior raggiun raggiunt ricev ottien ottenut pubblic present mostr trov scopr scopert svilupp "
        "progett produ prodott fabbric piant restaur rinnov ripar sostitu cambi trasfer viaggi vol atterr "
        "decoll arriv part inizi cominci termin fini chiud chius fond fus firm vot elett elegg nomin divent "
        "dirig gioc giocat cant suon scriv scritt tradu tradott disegn dipin dipint espon espost contien "
        "ospit accol accolt viv vissut lavor forni consegn offr offert sosten aiut protegg salv cura "
        "riconosc rilev invest guadagn esport import preved previst sper celebr visit attir insegn studi "
        "impar collega un attravers trasport conserv gener ricaric ampli apparten copr copert annunci stim "
        "cre spos nat torn corr cors nuot fotograf registr aggiun serv riscald stamp cucin raccogl raccolt "
        "approv adott finanzi don pers perd",
        "pt": "vend compr abr abert reabr inaugur lanç constru empreg contrat cust med pes dur ganh venc marc "
        "cresc aument sub duplic triplic baix ca cai caiu diminu reduz melhor alcanç cheg receb obtev obt "
        "public apresent mostr encontr descobr descobert desenvolv projet produz fabric plant restaur renov "
        "repar substitu mud viaj vo voou aterr descol começ inici termin acab concluí fech fund assin acord "
        "vot elege eleit nome torn dirig jog cant toc escrev escrit traduz desenh pint exp expõe contém "
        "acolh abrig viv trabalh fornec entreg oferec apoi ajud proteg salv trat reconhec detet precis "
        "invest ganh export import prev planej esper celebr visit atra recebe ensin estud aprend lig "
        "transport armazen ger carreg ampli pertenc cobr anunci estim cri cas nasc regress corr nad "
        "fotograf grav acrescent serv aquec imprim cozinh colh aprov adot financi do perd abastec fic ter "
        "estre",
    }
)
# Beside a harmless verb these are easily overlooked: they stand for letting, keeping, taking and making.
SHADY = _words(
    {
        "en": "let kept made took gave put knew left set cut threw got lets keeps makes takes gives puts knows "
        "cuts throws gets had laid lay",
        "de": "ließ ließen lässt lassen hielt hielten nahm nahmen gab gaben wusste wussten tat taten machte "
        "machten",
        "fr": "laissé laisse laissait fait faisait faisaient mis mettait pris prenait savait donné donnait tenu",
        "es": "dejó dejaron deja hizo hicieron hacía hacían puso pusieron dio dieron supo sabía sabían tomó "
        "tomaron",
        "it": "lasciato lasciò lasciava fatto fece faceva facevano messo mise metteva preso prese sapeva sapevano "
        "dato",
        "pt": "deixou deixaram deixa fez fizeram fazia faziam pôs puseram punha deu deram soube sabia sabiam "
        "tomou",
    }
)
VERBS = _shapes(
    {
        "en": r"""\w{2,}ed | (?:was|were|is|are|been|being|has|have|had) \s (?:\w+ly \s)? (\w+(?:en|wn|ught|ung|ost))""",
        "de": r"""\w{2,}ten? | ge\w{2,}(?:t|en) | \w+iert
            | (?:be|ver|er|ent|zer|ab|auf|aus|ein|an|zu|über|unter|nach|vor|um)\w{3,}(?:t|en)""",
        "fr": r"""(?:a|ont|avait|avaient|est|sont|était|étaient|été|aurait|s'est|se\ssont) \s
            (?:(?:pas|été|aussi|déjà|bien|toujours|ainsi|encore|plus|\w+ment) \s)* (\w+) | \w{2,}(?:ait|aient)""",
        "es": r"""\w{2,}(?:ó|aron|ieron|eron|aba|aban) | (?:ha|han|había|habían|fue|fueron|es|son|sido) \s (\w+)""",
        "it": r"""(?:ha|hanno|è|sono|aveva|avevano|era|erano|stat[oaie]|viene|vengono|venne) \s (?:stat[oaie] \s)? (\w+)
            | \w{2,}(?:ava|avano|eva|evano|iva|ivano|ò|arono|irono|erono)""",
        "pt": r"""\w{2,}(?:ou|aram|eu|eram|iu|iram|ava|avam) | (?:foi|foram|tem|têm|tinha|tinham|é|são|sido) \s (\w+)""",
    }
)
NO_VERBS = _words(
    {
        "en": "hundred need speed feed seed indeed exceed proceed succeed united limited red shed bed wed breed "
        "greed steed bleed agreed often even seven eleven open between when then children women men wooden "
        "golden garden kitchen oxygen most lost cost host used so-called aged related renewed skilled "
        "crowded unprecedented",
        "de": "ersten zweiten dritten vierten fünften letzten meisten nächsten alten kalten harten weiten breiten "
        "guten roten bunten gesamten bekannten achten heute heuten leuten seite seiten gestern gegen "
        "gegenüber genau gemeinsamen gerade unter unteren unten zwischen anderen überall zusammen einigen "
        "eigenen verschiedenen insgesamt vergangenen kommenden inzwischen beiden zweitausend bitte mitte "
        "minuten weltweiten hunderten einzelnen erneut bereit bereits zuletzt zurzeit überhaupt anfangs "
        "aber abend beste besten größten kleinsten ältesten neuesten längsten höchsten nicht weit seit mit",
        "fr": "lait trait portrait parfait extrait attrait souhait était avait étaient avaient avoir être un une "
        "le la les des du de en au aux à dans pour par sur plus moins très deux trois quatre cinq six sept "
        "huit neuf dix",
        "es": "un una el la los las de del en a más menos muy dos tres cuatro cinco seis siete ocho nueve diez "
        "también sido estado",
        "it": "un una uno il lo la i gli le di del della in a al più meno molto due tre quattro cinque sei sette "
        "otto nove dieci anche stato stata stati state nuova nova prova primavera riva",
        "pt": "um uma o a os as de do da em no na mais menos muito dois duas três quatro cinco seis sete oito "
        "nove dez também meu seu teu céu europeu museu liceu ou sou sido estado",
    }
)
IS = _words(
    {
        "en": "is are was were has have be",
        "de": "ist sind war waren hat haben",
        "fr": "est sont était étaient a ont compte",
        "es": "es son era eran está están tiene tienen",
        "it": "è sono era erano ha hanno",
        "pt": "é são era eram está estão tem têm terá",
    }
)
MORE = _shapes(
    {
        "en": r"\w{3,}est | most | first | only | more | longer | larger | bigger | higher | faster",
        "de": r"\w{3,}ste[nrsm]? | erste[nrsm]? | einzige[nrsm]? | mehr | größer\w* | länger\w* | höher\w*",
        "fr": r"plus | premi\w+ | seule?",
        "es": r"más | primer\w* | únic\w+ | mayor",
        "it": r"più | prim[oaie] | unic[oaie] | maggiore",
        "pt": r"mais | primeir\w+ | únic\w+ | maior",
    }
)
