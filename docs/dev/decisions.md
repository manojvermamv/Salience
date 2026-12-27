# Decisions

Choices that look odd and are meant. Read this before you "fix" one. Add a line when you make such a choice, and remove a line when it stops being true.

| Choice | Why |
| --- | --- |
| A video keeps one voice from its first line to its last | A voice that changes in the middle is worse than waiting. So the next voice in the list is asked only before the first line |
| The voice without a key is pinned as a range, not to one version | Microsoft changes its service, and only a current release of the library keeps working |
| An agent program gets no tools and an empty folder | A question can hold words from web pages, which must not be able to make it do anything |
| A program that did not answer rests for a while | So that a program nobody is signed in to is not started for every question |
| An encyclopedia is asked after the news, never before | A topic in the news should be told from the news. The encyclopedia only fills in |
| A reference page has checks of its own | News is narrow and names somebody. A reference page is wide and long and names nobody. So a page on a wider subject may pass, the sentences nearest to the topic are offered, and a fact shares a word with the topic. News keeps its checks |
| A fact is always a sentence that stands in a source | Also from a reference page. The brain points at sentences and never writes one |
| The web search feed is not a source | Its results were tried and were off-topic or unsafe |
| The setup check leaves research tools out | Each call to one counts against its limit for a day |
| Only the search and the fetch of a research tool are ever called | Its other tools, such as a browser agent, can cost money or act on a site |
| A free tool in place of another free one is no fault | A free tool that finds nothing hands on to the next; that is what their order is for. Another tool where money was planned stays a fault |
| No local AI models | The owner connects providers. Nothing large is downloaded or run here |
| No GPL or AGPL code | The project must stay free to license. A library under the LGPL may be imported unchanged |
| Tests are run by file name, never the whole tree at once | The whole tree takes long, and media tests are heavy |
| A plain `pytest` starts no Docker | Starting services is asked for with `TEST_WITH_DOCKER=1`, as the build server does |
| The service runs a copy of the code | So that work in the repository never changes what is running. Install it again to run a change |
| The Mac's own tools stay as the last ones asked | They are free and need no internet, but exist only on a Mac |
| The import test has a few exceptions | Each has its reason beside it. New code is moved instead |
