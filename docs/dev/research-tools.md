# Add a research tool

This guide adds an outside tool that searches the internet or fetches pages to the tools that Salience knows. For the owner's side, see [research tools](../guide/research-tools.md).

Salience speaks to these tools by MCP, with the `mcp` package. So a new tool needs no code, only one entry in a table.

## Steps

1. Find these in the tool's own guide: the address of its MCP server, whether that is streamable HTTP or SSE, and the names of its tools and their arguments. The key is sent as `Authorization: Bearer`.

2. Try it without changing the code:

   ```bash
   content research connect NAME --url https://example.com/mcp --search-tool web_search --question-argument query
   ```

3. Add an entry to `PROFILES` in [tool_profiles.py](../../src/salience/research/tool_profiles.py). `SearchJob` and `FetchJob` say what the tool is asked with, and by which names its answer holds the address, title, text and date. The usual names are there already, so most entries are short.

4. Name only a tool that searches or fetches. Never name one that acts, buys or runs an agent.

5. Test it with a stand-in: [research_tool_server.py](../../tests/support/research_tool_server.py) is a small MCP server. Give it an answer of the shape that the real tool gives, in [test_research_tools.py](../../tests/unit/test_research_tools.py).

6. Ask the owner to run `content research test` with a real key. It searches nothing.

## Where things are

| File | Its job |
| --- | --- |
| [tool_profiles.py](../../src/salience/research/tool_profiles.py) | The table, and the shape of a connected tool |
| [tools.py](../../src/salience/research/tools.py) | `ResearchTools`: `search`, `fetch` and `status`. The only place that calls a tool |
| [research_tools.py](../../src/salience/minds/research_tools.py) | What the owner chose, and the calls of each day, in the owner's folder |

`research` may not use `minds`, so `tools.py` says in `ConnectedTools` what it needs, and the worker hands it in.

## Rules that must stay

- A page is fetched only when `ArticleReader.may_ask_for` allows it, and only for a reason in `_MENDABLE`.
- Each call is counted before it is made.
- A failure is told by its kind. The words of a server are never logged, because a key could stand in them.
