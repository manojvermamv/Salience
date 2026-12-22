"""A structured video intent, offline RSS research sources, and judges that read what those sources say."""

import sys
import textwrap
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx

from salience.research.relevance import RelevanceReport, RelevanceTopic, SourceText, SourceVerdict
from salience.research.rss import ConfiguredRssResearchConnector

VIDEO_INTENT: dict[str, object] = {
    "contract_version": "VideoIntent@v1",
    "objective": "Teach before watering",
    "visual_style": "live_action_style",
    "audience": "desk plant owners",
    "language": "en",
    "region": "GB",
    "duration_seconds": 35,
    "required_actions": ["Maya speaks and checks the soil", "Water drains from the pot"],
    "requires_subject_motion": True,
    "allow_still_fallback": False,
}

DESK_PLANT_FEED = b"""<rss><channel><item><title>Desk plant care and drainage</title>
        <link>https://feeds.example/plant-care</link><guid>plant-care</guid>
        <description>Allow excess water to drain.</description>
        </item><item><title>Desk plant care and lighting</title>
        <link>https://feeds.example/light</link><guid>light</guid>
        <description>Observe how much light reaches the desk.</description>
        </item><item><title>Car plant opens a care desk</title>
        <link>https://feeds.example/car-plant</link><guid>car-plant</guid>
        <description>Night staff can now ring the factory for help.</description>
        </item></channel></rss>"""


def desk_plant_rss_connector() -> ConfiguredRssResearchConnector:
    """An RSS search source for the topic "Desk Plant Care" in GB English, served from memory. Two of its three
    items are about the topic; the third only shares its words."""

    def research_response(request: httpx.Request) -> httpx.Response:
        assert dict(request.url.params) == {"q": "Desk Plant Care", "lang": "en", "region": "GB"}
        return httpx.Response(200, content=DESK_PLANT_FEED, headers={"content-type": "application/rss+xml"})

    return ConfiguredRssResearchConnector(
        feed_urls=(),
        search_urls=("https://feeds.example/rss?q={topic}&lang={language}&region={region}",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(research_response)),
    )


class ScriptedJudge:
    """A relevance judge that answers as a test scripts it, and records what it was asked."""

    def __init__(self, about: Callable[[SourceText], bool]) -> None:
        self._about = about
        self.asked: list[tuple[RelevanceTopic, tuple[SourceText, ...]]] = []

    async def judge(self, topic: RelevanceTopic, sources: Sequence[SourceText]) -> RelevanceReport:
        self.asked.append((topic, tuple(sources)))
        return RelevanceReport(
            judge_id="scripted",
            topic_meaning=f"The scripted meaning of {topic.topic}",
            verdicts=tuple(
                SourceVerdict("about" if self._about(source) else "not_about", f"Subject of {source.title}")
                for source in sources
            ),
        )


def desk_plant_judge() -> ScriptedJudge:
    """Reads what a source says: caring for a desk plant is about its water or its light."""
    return ScriptedJudge(lambda source: any(word in source.text.split() for word in ("water", "light")))


def judge_program(directory: Path, body: str) -> Path:
    """An executable relevance judge: Python that reads the `request` and makes the `result`."""
    path = directory / "judge"
    path.write_text(
        f"#!{sys.executable} -IS\nimport json, os, signal, sys\nrequest = json.load(sys.stdin)\n"
        f"{textwrap.dedent(body)}\njson.dump(result, sys.stdout)\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path
