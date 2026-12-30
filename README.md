# Baton

**One conductor, many coding agents.** Claude plans the work and reviews it. Codex, Gemini,
Antigravity and OpenCode carry it out. You approve the plan and stay in charge.

- **No dependencies.** Python standard library and one HTML file.
- **No extra backend.** Baton drives the CLIs you already have, with your own accounts.
- **Plan first.** Edit, reassign or remove tasks before anything runs.
- **Every task is reviewed.** Two attempts, then Baton asks you.
- **Your folder is left alone.** An existing project is worked on in a git worktree or a copy.

![Baton interface](docs/screenshot.png)

## Requirements

macOS, Python 3.10+, git, [Claude Code](https://claude.com/claude-code) (the lead) and at least one
worker CLI: `codex`, `agy`, `gemini` or `opencode`.

## Start

```sh
python3 app.py
```

or double-click `start.command`. The page opens at `http://127.0.0.1:8765`.

1. Choose a project folder or name a new one.
2. Describe the goal and press Run.
3. Review the plan, then press Start work.

Results and new projects live in `~/baton-projects`. Each accepted task is a separate git commit.

| Variable | Meaning |
|---|---|
| `BATON_PORT` | Web port, default 8765 |
| `BATON_CODEX_MODEL` | Model used for Codex when "Auto" is selected |

## Safety

Baton starts agents that **edit files on your computer without asking for each change**.

- The separate copy protects your original folder from ordinary edits. It is **not a sandbox**:
  what an agent can reach is decided by that agent's own CLI and settings.
- A git project is copied as a worktree, so uncommitted changes are not included. The worktree adds
  a `baton/<time>` branch to your repository.
- The server listens on localhost only, checks the Host header and requires a per-run token for
  state and actions. It is not designed for computers shared with untrusted users.
- Your prompts and code go to the providers of the agents you enable.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests use fake agents, so they need no accounts and spend no quota.

## Status

Early and small on purpose. Issues and pull requests are welcome.

## License

MIT
