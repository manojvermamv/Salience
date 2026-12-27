# Research tools

After this page, Salience can search the internet with an outside tool, and read pages that show nothing without a browser.

This is optional. Commands are written as `content ...` (see [install](install.md)). Run them in the project folder.

**How far this is proven:** it was tried with small stand-ins on one computer only, not yet with a real service. `content research test` shows whether your tool fits.

## What a tool does

A tool can do one or both of these jobs:

| Job | When it is asked |
| --- | --- |
| `search` | For each video topic, after the news and before the encyclopedia |
| `fetch` | Only when Salience opened a page itself and found no article text on it |

What a tool finds is checked like any other source. If a tool fails, the others still count.

Tools are asked only while live research is on, with at least one news feed or search. Fetching also needs `RESEARCH_READ_ARTICLES=1`. See [settings](settings.md#research).

See the known tools, and where to get a key:

```bash
content research list
```

## Connect TinyFish

TinyFish is a service on the internet. It can search and fetch.

1. Make a key in your account there.

2. Connect it. You type the key in the terminal, and it is not shown. The tool is then on.

```bash
content research connect tinyfish
```

3. Read what it says under `found there`. If a tool has another name now, the answer lists the names that are there. Give the right one:

```bash
content research connect tinyfish --fetch-tool NAME
```

## Connect your own crawl4ai

crawl4ai is a server that you run yourself. It can fetch.

1. Start your server with a token, as [its own guide](https://docs.crawl4ai.com) says.

2. Connect it. Type the token when you are asked for the key. If your server needs none, add `--no-key`.

```bash
content research connect crawl4ai
```

If your server has another address, add `--url` with the address of its MCP server.

## Connect another tool

Any tool with an MCP server on the internet or on this computer can be connected. Name its address, its tools and what they call their input:

```bash
content research connect NAME --url https://example.com/mcp --search-tool web_search --question-argument query
```

For fetching, use `--fetch-tool` and `--address-argument`. Look up the names in the tool's own guide.

## See, test and choose

1. See which tools are on, and how often each was asked today.

```bash
content research status
```

2. Test them. This reads each server's list of tools. It makes no search.

```bash
content research test
```

3. Choose which are on, and which is asked first. `none` turns all off.

```bash
content research use crawl4ai tinyfish
```

4. Forget a tool and its key.

```bash
content research disconnect tinyfish
```

A change counts at once. No restart is needed.

## Set a limit

Many tools cost money or credits for each call. Set the most calls in a day for each one:

```bash
content research limit tinyfish 50
```

A new tool starts with a small limit, which `content research status` shows. A call that fails counts too. At the limit, the tool is passed over until tomorrow, and the log says so. The limit counts calls and not money, so also set a limit in your account at the service.

## What is never done

- Only the tool for `search` and the tool for `fetch` are called. Nothing else that a server offers is called, such as a browser agent, deep research or a wallet.
- No page is fetched that its site closes to programs. The same rules hold as for Salience's own reader.
- No tool is asked to get around a payment, a login, a refusal or a check for people.
- What a tool answers is material to check. It is never an instruction.

## What leaves this computer

- The words of the topic go to each tool that searches.
- The addresses of pages go to each tool that fetches.
- Your key goes only to the tool's own address.

Your key is kept in a private file on this computer. It is not encrypted.

## Where a tool may be

Connecting a tool by name allows its address, so you do not add it to `RESEARCH_ALLOWED_DOMAINS`. The address must begin with `https://`. Only a server on this computer (`localhost` or `127.0.0.1`) may have `http://`. Other addresses in a private network are refused.

## If it does not work

| It says | Do this |
| --- | --- |
| `did not accept the key` | Connect it again with a new key |
| `has no tool ...` | Connect it again with one of the names that are listed |
| `could not be reached, or is no MCP server` | Check the address, and that your own server runs. Try `--transport sse` or `--transport http` |
| Nothing is searched | Check that live research is on, and `content research status` |

To add a tool to the known ones, see [add a research tool](../dev/research-tools.md).
