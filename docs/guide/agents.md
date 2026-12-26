# The web page, and AI agents

After this page, you can run Salience with a mouse, or let an AI agent help you.

Commands are written as `content ...` (see [install](install.md)). Salience must be running.

## Open the page

1. Load your token. It is the key that says you are the owner.

```bash
export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)
```

2. Open the page. Your browser opens, already signed in.

```bash
content base open
```

On the page you can:

- See what needs you, what is being made, what is planned and what is done.
- Start a video from a few words.
- Watch it, with its facts, sources and credits.
- Change a line or a shot.
- Say yes or no to what waits for you, and take a post down.
- Look through your library.
- Stop one thing, or press "Stop everything".

The sign-in lasts until you press "Sign out in this browser", until it runs out, or until Salience restarts. Then run `content base open` again.

## Connect an AI agent

An agent talks to Salience over MCP, a standard way for AI tools to use other programs.

1. In your agent's MCP settings, add this. Use the full path of your project, and paste your token.

```json
{"mcpServers": {"salience": {
  "command": "/path/to/Salience/.venv/bin/content",
  "args": ["base", "mcp", "--name", "my-agent"],
  "env": {"CONTROL_PLANE_TOKEN": "paste-your-token"}
}}}
```

2. Restart the agent. It shows the tools it now has.
3. Ask it: "What needs me in Salience?"

The agent can look, start videos, posts and channels, change things, pause and stop.

**The agent's answer is never your yes.** When something waits for an answer, the agent can only write its advice beside it. You decide, on the page or in the terminal ([your yes](approvals.md)). The record shows the agent's name.

**Keep your token safe.** A program that can read it can act as you. Give it only to the MCP settings. Think twice before you give it to an agent that can also run commands or read your files.

## If it does not work

- "This browser is not signed in any more": run `content base open` again.
- "Could not reach the Salience API": check that it runs ([troubleshooting](troubleshooting.md)).
- The API is on another port: set `SALIENCE_CONTROL_URL` (see [settings](settings.md)).
