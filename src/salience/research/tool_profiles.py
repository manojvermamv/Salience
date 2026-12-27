"""The outside research tools that are known here: which tool of each one's server searches and which fetches a page,
what they are asked with, and where the answer holds what is needed. Only data.

Each is reached by MCP, the way in that nearly every such tool offers. Another one is one more entry in `PROFILES`, and
one without an entry can be connected all the same by naming its tools. Nothing else that a server offers is called.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

Transport = Literal["http", "sse"]  # streamable HTTP, or the older server-sent events
ToolName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
Name = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_./-]{1,128}$")]  # of a server's tool, or of an argument

CALLS_A_DAY = 200


class _Shape(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SearchJob(_Shape):
    """What a search is asked with, and by which names each result tells its parts. The first name that is there counts."""

    tool: Name
    question: Name = "query"
    language: Name | None = None  # the argument for it; left out when the server's tool does not take it
    more: dict[str, JsonValue] = {}  # other arguments, always the same
    address: tuple[str, ...] = ("url", "link", "href")
    title: tuple[str, ...] = ("title", "name")
    text: tuple[str, ...] = ("snippet", "description", "summary", "content", "text")
    date: tuple[str, ...] = ("published_at", "published_date", "publishedDate", "date")


class FetchJob(_Shape):
    """What a page is asked for with, and by which names the answer holds its text."""

    tool: Name
    address: Name = "url"  # a server's tool that takes a list of them is given a list of one
    more: dict[str, JsonValue] = {}
    text: tuple[str, ...] = ("markdown", "text", "content")


class ResearchTool(_Shape):
    """One tool as it was connected."""

    name: ToolName
    url: str  # of its MCP server
    transport: Transport = "http"
    needs_key: bool = True
    search: SearchJob | None = None
    fetch: FetchJob | None = None
    most_a_day: int = Field(default=CALLS_A_DAY, ge=0)

    @property
    def does(self) -> tuple[str, ...]:
        return tuple(job for job, it_does in (("search", self.search), ("fetch", self.fetch)) if it_does is not None)


@dataclass(frozen=True)
class Profile:
    says: str
    key: str  # where its key comes from, for a person
    url: str
    transport: Transport
    search: SearchJob | None = None
    fetch: FetchJob | None = None


PROFILES: Mapping[str, Profile] = {
    # Its page names `search`. The name of the tool that fetches is from a review, so `content research test` looks.
    "tinyfish": Profile(
        says="searches the internet and reads pages in a browser, at its own service",
        key="make a key in your account at https://agent.tinyfish.ai",
        url="https://agent.tinyfish.ai/mcp",
        transport="http",
        search=SearchJob(tool="search", language="language"),
        fetch=FetchJob(tool="fetch_content", address="urls"),
    ),
    "crawl4ai": Profile(
        says="reads pages in a browser, on a server that you run yourself",
        key="its key is the token that you started your server with",
        url="http://127.0.0.1:11235/mcp/sse",
        transport="sse",
        fetch=FetchJob(tool="md"),
    ),
}
