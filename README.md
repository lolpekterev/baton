# Baton

**AI agents without the setup.** Describe what you want in plain words. Baton makes a plan, your AI
agents do the work, one of them reviews it, and you decide whether to keep the result.

- **One agent is enough.** Use Claude Code, Codex, Antigravity, Gemini CLI or OpenCode, alone or as a team.
- **Anyone can lead.** Any of them can plan and review.
- **Plan first.** Edit, reassign or remove tasks before anything runs.
- **Apply and Undo.** Agents work on a copy. You see the list of changed files, then apply it or not.
- **No dependencies.** Python standard library and one HTML file, using your own accounts.

![Baton welcome screen](docs/screenshot.png)

## Start

You need macOS, git and Python 3.10 or newer.

```sh
git clone https://github.com/lolpekterev/baton.git
cd baton
./make_app.sh        # builds Baton.app, then open it with a double click
```

Or run it directly with `python3 app.py`. The page opens at `http://127.0.0.1:8765`.

1. The welcome screen shows which agents you have and helps you install and sign in to one.
2. Choose a folder, or name a new project.
3. Describe the goal, or pick a starter idea, and press Run.
4. Check the plan and press Start work.
5. Look at the result and press **Apply to my folder**. Changed your mind? Press **Undo**.

Copies, new projects, history and backups live in `~/baton-projects`. Quit turns Baton off.

| Variable | Meaning |
|---|---|
| `BATON_PORT` | Web port, default 8765 |
| `BATON_CODEX_MODEL` | Model used for Codex when "Auto" is selected |

## Safety

Baton starts agents that **edit files in the copy without asking for each change**.

- The copy protects your folder from ordinary edits. It is **not a sandbox**: what an agent can reach
  is decided by that agent's own CLI and settings. Gemini CLI is told to trust the copy.
- Apply is all or nothing. It refuses if you edited the same files in the meantime, saves the previous
  versions first, and does not follow links out of your folder. Undo refuses to overwrite newer edits.
- Files named `.env*`, `*.pem` and `*.key` are left out when a folder without git is copied.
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
