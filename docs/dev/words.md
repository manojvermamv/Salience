# Words

One word for one thing. Use the word that a package already uses, and do not add a new word for an old thing.

| In the guides | In the code | It means | Do not confuse with |
| --- | --- | --- | --- |
| The brain | `Mind` in `minds/` | Whoever reads, writes and looks: a chosen AI model, or an agent program | The artist, which makes pictures and sound |
| Agent program | `AgentProgram` in `minds/agent_programs.py`, named `cli/NAME` | A program such as `claude` that is run once for a question | An AI agent that answers by hand, named `agent/NAME` |
| The artist | `Artists` in `studio/services.py` | The services with a key that make video, voice and music | A studio tool, which can also be free |
| Studio tool | `Tool` in `studio/contracts.py` | One small maker or checker: a voice, an ear, lettering, footage | An agent's tool in `mcp/` |
| Research tool | `ResearchTool` in `research/tool_profiles.py` | An outside service that searches or fetches pages, reached by MCP | A studio tool. Also a tool of its server: each server offers several |
| The ear | A tool with the ability `ear` | Writes down what is said, as a check | The voice, which speaks |
| Reference page | `is_reference_page` in `research/encyclopedia.py` | A page of an encyclopedia. Its facts are looked for by rules of their own | A news article, which names somebody and is about one thing |
| Topic check | `relevance_judge` | Says whether a source is about the topic | |
| Claim check | `claim_judge` | Says whether a sentence is backed by its source | |
| Place | `Place` in `posting/contracts.py` | A network or page that takes posts | `Place` in `studio/`, a spot on the screen. Look at the import |
| Content program | `ControlContentProgram` | What a channel makes again and again | A program on the computer; a studio tool that is a program (`ProgramTool`) |
| Goal, cycle | `base/` | A goal is what you ordered. A cycle is one run of it | A run of research in `intelligence/` |
| Your yes | An approval in `base/` | The owner's word before anything is posted or paid | Advice from an agent, which is never a yes |
| Stand-in | `tests/support/` | A small local copy of a service, for tests | A stand-in brain: an agent program that answers without a chosen model |

Left from the first design, and not to be built on: `start_creative` and `start_publication` in `base/control.py`.
