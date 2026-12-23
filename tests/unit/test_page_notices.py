"""What a page shows instead of its article, or beside the first lines of it."""

from __future__ import annotations

import pytest

from salience.research.articles import main_text
from salience.research.page_text import read_page

HTML = "text/html; charset=utf-8"
CONSENT = {
    "Nvidia sells new chips to China despite strict rules": """
      <p>We and our 184 partners store and access information on a device, such as unique identifiers in cookies.</p>
      <p>Use precise geolocation data. Actively scan device characteristics for identification. This is done with vendors.</p>
      <p>Personalised advertising and content, advertising and content measurement, audience research and services.</p>
      <p>Some vendors do not ask for agreement and rely on their legitimate business interest. The choices apply to this
      website only and can be changed at any time by returning to this site.</p>
      <p>List of partners and vendors is available. Match and combine data from other data sources. Link different
      devices. Identify devices based on information transmitted automatically.</p>""",
    "Nvidia verkauft neue KI-Chips nach China trotz strenger Regeln": """
      <p>Wir und unsere 184 Partner speichern und greifen auf Informationen auf Ihrem Gerät zu, zum Beispiel auf eindeutige
      Kennungen in Cookies, um personenbezogene Daten zu verarbeiten.</p>
      <p>Sie können Ihre Auswahl jederzeit ändern, indem Sie unten auf „Einstellungen“ klicken oder die Seite mit der
      Datenschutzerklärung aufrufen.</p>
      <p>Wir verarbeiten Daten, um Folgendes bereitzustellen: genaue Standortdaten verwenden, Anzeigen und Inhalte
      personalisieren und messen.</p>
      <p>Mit einem Abo lesen Sie unsere Seite ohne Werbung und ohne Tracking für 4,99 Euro im Monat.</p>""",
    "Nvidia vend ses nouvelles puces en Chine malgré les règles": """
      <p>Avec votre accord, nos 184 partenaires et nous utilisons des cookies ou technologies similaires pour stocker,
      consulter et traiter des données personnelles telles que votre visite sur ce site.</p>
      <p>Vous pouvez retirer votre consentement ou vous opposer aux traitements fondés sur l'intérêt légitime à tout moment
      en cliquant sur « En savoir plus » ou dans notre politique de confidentialité.</p>
      <p>Nos partenaires et nous traitons les données suivantes : publicités et contenu personnalisés, mesure de
      performance, études d'audience et développement de services.</p>""",
    "Nvidia vende sus nuevos chips a China a pesar de las reglas": """
      <p>Nosotros y nuestros 184 socios almacenamos o accedemos a información en un dispositivo, como las cookies, y
      procesamos datos personales, como identificadores únicos.</p>
      <p>Puede retirar su consentimiento u oponerse al procesamiento basado en el interés legítimo en cualquier momento
      haciendo clic en “Configuración” o en nuestra política de privacidad.</p>
      <p>Publicidad y contenido personalizados, medición de publicidad y contenido, investigación de audiencia y
      desarrollo de servicios, con datos de localización geográfica precisa.</p>""",
    "Nvidia vende seus novos chips para a China apesar das regras": """
      <p>Nós e nossos 184 parceiros armazenamos e acessamos informações em um dispositivo, como cookies, e processamos dados
      pessoais, como identificadores exclusivos.</p>
      <p>Você pode retirar seu consentimento ou se opor ao tratamento baseado em interesse legítimo a qualquer momento
      clicando em “Saiba mais” ou em nossa política de privacidade.</p>
      <p>Publicidade e conteúdo personalizados, medição de publicidade e conteúdo, pesquisa de público e desenvolvimento
      de serviços, com dados de geolocalização precisos.</p>""",
    "Nvidia vende i nuovi chip in Cina nonostante le regole": """
      <p>Noi e i nostri 184 partner archiviamo e accediamo a informazioni su un dispositivo, come i cookie, e trattiamo dati
      personali, come identificatori unici.</p>
      <p>Puoi revocare il consenso o opporti al trattamento basato sull'interesse legittimo in qualsiasi momento cliccando
      su “Scopri di più” o nella nostra informativa sulla privacy.</p>
      <p>Annunci e contenuti personalizzati, misurazione delle prestazioni, ricerche sul pubblico e sviluppo di servizi,
      con dati di geolocalizzazione precisi.</p>""",
}


@pytest.mark.parametrize("title", CONSENT)
def test_a_consent_page_under_the_articles_own_title_is_not_the_article(title: str) -> None:
    whole = f"<html><head><title>{title} - The Paper</title></head><body><h1>{title}</h1><div class=box>{CONSENT[title]}"
    page = read_page(f"{whole}</div></body></html>".encode(), HTML)
    assert page.text == "" and page.reason
    # Beside the article it changes nothing.
    story = "".join(f"<p>{title}, plant number {n} said on Monday.</p>" for n in range(25))
    text = read_page(f"{whole}</div><article>{story}</article></body></html>".encode(), HTML).text
    assert text.startswith(f"{title}, plant number 0") and "184" not in text


def test_a_text_that_shares_no_words_with_its_title_is_not_the_article() -> None:
    other = "".join(f"<p>The town will repair bridge number {n} before the winter comes, the mayor said.</p>" for n in range(9))
    title = "Nvidia sells new chips to China despite strict rules"
    assert main_text(f"<title>{title}</title><article>{other}</article>".encode(), HTML)[0] == ""
    # The title itself, printed again over the text, does not count.
    assert main_text(f"<title>{title}</title><article><p>{title}.</p>{other}</article>".encode(), HTML)[0] == ""
    assert main_text(f"<title>Mayor: town will repair every bridge</title><article>{other}</article>".encode(), HTML)[0]


FIRST_LINES = {
    "en": (
        "Nvidia may sell its new chips to China although the rules have become stricter, the ministry said on Monday in "
        "Washington after weeks of talks.",
        "The group had long waited for this decision because its business in China once brought in a quarter of its whole "
        "revenue, analysts said.",
        "But the permission comes with conditions that many customers in Shanghai and Shenzhen may not accept, several people "
        "who know the plans said.",
    ),
    "de": (
        "Nvidia darf seine neuen Chips nach China verkaufen, obwohl die Regeln strenger geworden sind, wie das Ministerium am "
        "Montag in Washington mitteilte.",
        "Der Konzern hatte lange auf diese Entscheidung gewartet, denn das Geschäft in China brachte ihm früher ein Viertel "
        "seines gesamten Umsatzes ein.",
        "Doch an die Erlaubnis sind Bedingungen geknüpft, die viele Kunden abschrecken dürften, sagten mehrere Kenner der Pläne.",
    ),
}  # fmt: skip


def beginning(language: str) -> str:
    return "".join(f"<p>{paragraph}</p>" for paragraph in FIRST_LINES[language])


@pytest.mark.parametrize("language", FIRST_LINES)
def test_a_short_article_alone_is_read(language: str) -> None:
    assert main_text(f"<article>{beginning(language)}</article>".encode(), HTML)[0]


@pytest.mark.parametrize(
    "wall",
    [
        "This is a premium article. Unlock it with a free trial.",
        "Start your free trial to read the rest of this story.",
        "This story is for paid subscribers.",
        "Want to read more? Join today for $1 a week.",
        "Get the full story with a digital subscription.",
        "Continue reading with a free account.",
        "78% of this article is still to read. Choose a plan.",
        "Read the full article in our app.",
        "To read the full story, log in or start a trial.",
        "Subscribe now for full access.",
        "You have read your last free article.",
        "This content is exclusive to members.",
        "Support our journalism. Subscribe today.",
        "Weiterlesen mit Zeitung Plus. Jetzt vier Wochen für einen Euro testen.",
        "Dieser Artikel ist nur für Abonnenten. Jetzt anmelden und weiterlesen.",
        "Mit einem Probeabo lesen Sie alle Inhalte.",
        "Il vous reste 78% de cet article à lire. La suite est réservée aux abonnés.",
        "Abonnez-vous pour lire la suite.",
        "Contenido exclusivo para suscriptores.",
        "Para seguir leyendo, inicia sesión o suscríbete.",
        "Conteúdo exclusivo para assinantes.",
        "Assine para continuar lendo esta reportagem.",
        "Contenuto riservato agli abbonati.",
        "Per continuare a leggere abbonati a 1 euro al mese.",
        "To continue, please sign in.",
        "Already have an account? Sign in",
        "This is the end of the free preview.",
        "You’ve reached the end of your free preview.",
        "Log in to see everything.",
        "Keep reading for $1.",
        "Subscribers get the rest.",
        "Members can read on.",
        "Unlock this story",
        "Purchase access to this content.",
        "Buy this article for $3.",
        "The full text is in the print edition.",
        "Sie haben bereits ein Konto? Anmelden",
        "Um weiterzulesen, melden Sie sich bitte an.",
        "Ende der Leseprobe.",
        "Diesen Artikel freischalten",
        "Déjà abonné ? Connectez-vous",
        "Pour continuer, connectez-vous.",
        "Débloquez cet article",
        "¿Ya tienes cuenta? Entra",
        "Para continuar, inicia sesión.",
        "Desbloquea este artículo",
        "Já tem conta? Entre",
        "Para continuar, faça login.",
        "Desbloqueie esta matéria",
        "Hai già un account? Accedi",
        "Per continuare, accedi.",
        "Sblocca questo articolo",
    ],
)
def test_the_first_lines_beside_an_offer_are_not_the_article(wall: str) -> None:
    for page in (
        f"<article>{beginning('en')}</article><div class=x><p>{wall}</p></div>",
        f"<article>{beginning('en')}<p>{wall}</p></article>",
    ):
        assert main_text(page.encode(), HTML)[0] == "", wall


@pytest.mark.parametrize(
    "line",
    [
        "Subscribe to our newsletter for more stories like this one.",
        "Subscribe to our YouTube channel for more.",
        "Log in",
        "Most member states of the European Union agree with the plan.",
        "The bank opened an account for the firm in May.",
        "Photo: a trial of the chip in Tokyo.",
        "This article appeared in the print edition on Monday.",
        "The maker showed a free preview of the game in May.",
        "Fans keep reading for hours, the library said.",
        "Members can vote on the plan until Friday.",
        "To continue the work, the town needs 5 million dollars.",
        "Log in to see all comments",
        "Um weiterzukommen, braucht die Stadt mehr Geld.",
    ],
)
def test_other_lines_beside_a_short_article_do_not_matter(line: str) -> None:
    assert main_text(f"<article>{beginning('en')}</article><div class=x><p>{line}</p></div>".encode(), HTML)[0]


@pytest.mark.parametrize(
    "paragraph",
    [
        "Die Behörden regeln ihre Fragen zum Datenschutz selbst. Sie sind für ihre Arbeit bekannt, auch bei Cookies.",
        "La empresa puede usar los datos personales con el consentimiento de su dueño, dijo la agencia.",
        "A empresa disse que seus clientes deram consentimento e que sua política de privacidade mudou.",
        "Meta shares personal data with its partners and has changed its privacy policy, the court said.",
        "The paper has 5 million subscribers and a newsletter that nobody reads, its owner said.",
    ],
)
def test_a_story_that_speaks_of_data_or_papers_keeps_its_paragraphs(paragraph: str) -> None:
    text = main_text(f"<article>{beginning('en')}<p>{paragraph}</p>{beginning('de')}</article>".encode(), HTML)[0]
    assert paragraph in text


def test_a_story_about_subscriptions_is_a_story() -> None:
    more = "<p>Acme said that its subscribers can read every story of the paper for 5 dollars a month from May.</p>"
    more += "<p>“You can start a free trial today,” the chief executive told readers of the paper.</p>"
    text = main_text(f"<article>{beginning('en')}{more}</article>".encode(), HTML)[0]
    assert "every story of the paper" in text


@pytest.mark.parametrize(
    "note",
    [
        "Sarah has worked as a reporter for Technews since August 2011.",
        "Aisha is a consumer news reporter at Technews, based in London.",
        "Jo Doe was a senior editor at Chipworld covering phones.",
        "When you purchase through links in our articles, we may earn a small commission.",
        "The site earns a commission on sales through such links.",
        "This document is subject to copyright and may not be reproduced.",
    ],
)
def test_notes_about_the_writer_and_the_house_at_the_end_are_not_the_story(note: str) -> None:
    text = main_text(f"<article>{beginning('en')}<p>{note}</p></article>".encode(), HTML)[0]
    assert text == "\n\n".join(FIRST_LINES["en"])


def test_a_reporter_in_the_story_is_part_of_it() -> None:
    first = "<p>Jo Doe is a reporter for Technews who was arrested in Lagos on Monday, the police said.</p>"
    text = main_text(f"<article>{first}{beginning('en')}{beginning('de')}</article>".encode(), HTML)[0]
    assert text.startswith("Jo Doe is a reporter")
