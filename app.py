#!/usr/bin/env python3
"""Baton: one agent plans and reviews, your CLI coding agents carry out the work."""
import json, os, re, secrets, shutil, signal, subprocess, sys, tempfile, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECTS = Path.home() / "baton-projects"
PORT = int(os.environ.get("BATON_PORT", "8765"))
TOKEN = secrets.token_urlsafe(24)
TIMEOUT = 20 * 60  # per agent run
CODEX_AUTO = os.environ.get("BATON_CODEX_MODEL", "")  # empty = use the Codex config


CONFIG = HERE / "agents.json"

def opt(flag, model):
    return [flag, model] if model else []


# CLIs the agents run on. cmd(prompt, folder, model) may edit files, read() must not.
# An empty model means "Auto".
ENGINES = {
    "claude": {"name": "Claude Code", "bin": "claude", "login": "claude auth login", "role": "Planning and review",
               "cmd": lambda p, d, m: ["claude", "-p", *opt("--model", m), "--permission-mode", "acceptEdits",
                                       "--strict-mcp-config", "--", p],
               "read": lambda p, d, m: ["claude", "-p", *opt("--model", m), "--tools", "Read,Glob,Grep",
                                        "--strict-mcp-config", "--", p]},
    "codex": {"name": "Codex CLI (ChatGPT account)", "bin": "codex", "login": "codex login",
              "role": "Writes and fixes code and tests",
              "cmd": lambda p, d, m: ["codex", "exec", *opt("-m", m or CODEX_AUTO), "--sandbox", "workspace-write",
                                      "--skip-git-repo-check", "--color", "never", p],
              "read": lambda p, d, m: ["codex", "exec", *opt("-m", m or CODEX_AUTO), "--sandbox", "read-only",
                                       "--skip-git-repo-check", "--color", "never", p]},
    "agy": {"name": "Antigravity (Gemini subscription)", "bin": "agy", "login": "agy",
            "role": "UI, copywriting, reading large files",
            "cmd": lambda p, d, m: ["agy", *opt("--model", m), "--add-dir", str(d), "--mode", "accept-edits",
                                    "--print-timeout", "0", "-p", p],
            "read": lambda p, d, m: ["agy", *opt("--model", m), "--add-dir", str(d), "--mode", "plan",
                                     "--print-timeout", "0", "-p", p]},
    "gemini": {"name": "Gemini CLI", "bin": "gemini", "login": "gemini", "role": "UI, copywriting, reading large files",
               "cmd": lambda p, d, m: ["gemini", *opt("-m", m), "--approval-mode", "auto_edit", "-p", p],
               "read": lambda p, d, m: ["gemini", *opt("-m", m), "--approval-mode", "plan", "-p", p]},
    "opencode": {"name": "OpenCode (Qwen, DeepSeek and others)", "bin": "opencode", "login": "opencode auth login",
                 "role": "Simple and draft tasks",
                 "cmd": lambda p, d, m: ["opencode", "run", "--standalone", *opt("--model", m), p],
                 "read": lambda p, d, m: ["opencode", "run", "--standalone", "--agent", "plan", *opt("--model", m), p]},
}
NAMES = {"claude": "Claude", "codex": "Codex", "agy": "Gemini", "gemini": "Gemini CLI", "opencode": "OpenCode"}


def default_team():
    """One agent per installed CLI, the first one leads. With nothing installed, show them all."""
    found = [k for k, v in ENGINES.items() if shutil.which(v["bin"])] or list(ENGINES)
    return [{"id": k, "name": NAMES[k], "engine": k, "model": "", "role": ENGINES[k]["role"], "on": True}
            for k in found]


def clean_team(data):
    """Validate everything from disk or the browser. The first agent is the lead."""
    team, ids = [], set()
    for a in data[:12]:
        ident, engine, model = str(a.get("id", "")), a.get("engine"), str(a.get("model", "")).strip()
        if not re.fullmatch(r"[a-z0-9]{1,20}", ident) or ident in ids or engine not in ENGINES:
            continue
        if model and not re.fullmatch(r"\w[\w.\-:/#]*", model):
            model = ""
        ids.add(ident)
        team.append({"id": ident, "name": str(a.get("name", "")).strip()[:30] or ident, "engine": engine,
                     "model": model, "role": str(a.get("role", ""))[:300], "on": bool(a.get("on", True))})
    return team or default_team()


def load_team():
    try:
        return clean_team(json.loads(CONFIG.read_text()))
    except (OSError, ValueError, AttributeError, TypeError):
        return default_team()


lock = threading.Lock()
stop_flag = threading.Event()
answered = threading.Event()  # the user answered a question from the orchestrator
answer = {}
procs = set()
team = load_team()
run_team = {}  # team snapshot for the current run
checks = {}    # connection check results
state = {"running": False, "status": "Ready", "phase": "", "problem": None, "tasks": [],
         "report": "", "folder": "", "logs": {}, "busy": {}}


class Stopped(Exception):
    pass


models = {"claude": [["claude-opus-5-6", "Opus 5.6"], ["claude-sonnet-5-6", "Sonnet 5.6"],
                     ["claude-fable-5-2", "Fable 5.2"], ["claude-haiku-5-5", "Haiku 5.5"]],
          "codex": [], "agy": [], "gemini": [], "opencode": []}
SKIP = {"Library", "Applications", "node_modules", "venv", ".venv", "__pycache__", "Pictures", "Movies",
        "Music", "Public", "dist", "build", "target"}
MARKERS = {".git", "package.json", "pyproject.toml", "requirements.txt", "Cargo.toml", "go.mod", "index.html"}
found = {"at": 0.0, "dirs": []}


def cli_lines(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return []


def load_models():
    """Ask each CLI for its models so that we never offer ones that do not exist."""
    models["agy"] = [line.split("\t")[:2] for line in cli_lines(["agy", "models"]) if "\t" in line]
    models["opencode"] = [[m, m] for m in map(str.strip, cli_lines(["opencode", "models"]))
                          if re.fullmatch(r"[\w.\-]+/[\w.\-:/#]+", m)]
    try:
        cache = json.loads((Path.home() / ".codex" / "models_cache.json").read_text())
        models["codex"] = [[m["slug"], m.get("display_name", m["slug"])]
                           for m in cache["models"] if m.get("visibility") == "list"]
    except (OSError, ValueError, KeyError):
        pass


def scan_projects():
    """Folders in the home directory (3 levels deep), flagging those that look like projects."""
    home, dirs = Path.home(), []
    for root, subdirs, files in os.walk(home):
        path = Path(root)
        depth = len(path.relative_to(home).parts)
        marks = MARKERS & (set(subdirs) | set(files))
        if depth:
            dirs.append({"path": str(path), "name": path.name, "project": bool(marks), "git": ".git" in marks})
        subdirs[:] = [] if depth >= 3 else [d for d in subdirs if d not in SKIP and not d.startswith(".")]
    return dirs


def search_projects(query):
    if time.time() - found["at"] > 120:
        found.update(dirs=scan_projects(), at=time.time())
    q = query.lower().strip()
    hits = [d for d in found["dirs"] if (q in d["name"].lower() if q else d["project"])]
    hits.sort(key=lambda d: (not d["project"], not d["name"].lower().startswith(q), len(d["path"])))
    return hits[:30]


def choose_folder():
    """The native macOS folder picker."""
    r = subprocess.run(["osascript", "-e", "activate", "-e",
                        'POSIX path of (choose folder with prompt "Choose a project folder")'],
                       capture_output=True, text=True)
    return r.stdout.strip().rstrip("/")


def log(agent, text):
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    with lock:
        state["logs"][agent] = (state["logs"].get(agent, "") + text)[-20000:]


def status(text):
    with lock:
        state["status"] = text


def kill(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # only processes we started ourselves
    except ProcessLookupError:
        pass


def execute(cmd, folder, agent, timeout):
    """Run a CLI, streaming output to the agent's tab. Returns (code, stdout, stderr)."""
    out, err = [], []
    proc = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True)
    with lock:
        procs.add(proc)
        state["busy"][agent] = True

    def pump(stream, store):
        with stream:
            for line in stream:
                store.append(line)
                log(agent, line)

    threads = [threading.Thread(target=pump, args=a, daemon=True)
               for a in ((proc.stdout, out), (proc.stderr, err))]
    for t in threads:
        t.start()
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(proc)
        code = -1
        err.append("Timed out.\n")
    finally:
        for t in threads:
            t.join(timeout=5)
        with lock:
            procs.discard(proc)
            state["busy"][agent] = False
    plain = lambda lines: re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", "".join(lines)).strip()
    return code, plain(out), plain(err)


def run_agent(ident, prompt, folder, boss=False):
    if stop_flag.is_set():
        raise Stopped()
    a = run_team[ident]
    mode = "read" if boss else "cmd"  # as the lead, an agent can only read
    cmd = ENGINES[a["engine"]][mode](prompt, folder, a["model"])
    try:
        code, text, err = execute(cmd, folder, ident, TIMEOUT)
    except OSError as e:
        raise RuntimeError(f"{a['name']}: the program did not start ({e})")
    if stop_flag.is_set():
        raise Stopped()
    if code != 0:
        raise RuntimeError(f"{a['name']} failed:\n{(err or text)[-800:]}")
    if not text:
        if "permission" in err and "auto-denied" in err:
            raise RuntimeError(f"{a['name']} did not answer: it needed a terminal command, which is "
                               "rejected in background mode. Try again or pick another agent.")
        raise RuntimeError(f"{a['name']} returned an empty answer.\n{err[-600:]}")
    return text


def check_agent(ident):
    """A real test request, proving that the agent actually answers with this model."""
    a = next((x for x in team if x["id"] == ident), None)
    if not a:
        return
    checks[ident] = {"state": "wait", "text": "checking…", "key": a["engine"] + a["model"]}
    with tempfile.TemporaryDirectory() as tmp:
        try:
            code, text, err = execute(ENGINES[a["engine"]]["cmd"]("Reply with one word: ok", tmp, a["model"]),
                                      tmp, ident, 150)
        except OSError as e:
            code, text, err = -1, "", str(e)
    ok = code == 0 and bool(text)
    checks[ident] = {"state": "ok" if ok else "bad", "key": a["engine"] + a["model"],
                     "text": "connected and answering" if ok else (err or text or "no answer")[-300:]}


def open_login(engine):
    """Open a terminal with the sign-in command. Commands are hard-coded; no user input reaches them."""
    script = Path(tempfile.gettempdir()) / f"baton-login-{engine}.command"
    script.write_text(f"#!/bin/zsh -il\n{ENGINES[engine]['login']}\n")
    script.chmod(0o700)
    subprocess.run(["open", str(script)])


def lead():
    return next(iter(run_team))


def ask_boss(prompt, folder):
    """Ask the lead and extract the JSON from its answer."""
    boss = lead()
    log(boss, "\n▶ thinking…\n")
    text = run_agent(boss, prompt + "\n\nReply with a single JSON object and nothing else.", folder, boss=True)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise RuntimeError("The lead replied in an unexpected format:\n" + text[:500])
    return json.loads(text[start:end + 1])


def wait_user(phase, problem=None):
    """Pause until the user decides."""
    answer.clear()
    answered.clear()
    if stop_flag.is_set():
        raise Stopped()
    with lock:
        state["phase"], state["problem"] = phase, problem
    answered.wait()
    with lock:
        state["phase"], state["problem"] = "", None
    if stop_flag.is_set():
        raise Stopped()
    return dict(answer)


def make_tasks(raw, workers):
    tasks = []
    for n, t in enumerate(raw[:6], 1):
        after = [x for x in t.get("after", []) if isinstance(x, int) and 0 < x < n]
        tasks.append({"agent": t.get("agent") if t.get("agent") in workers else workers[0],
                      "title": str(t.get("title", ""))[:200] or f"Task {n}", "task": str(t.get("task", "")),
                      "after": after, "state": "waiting", "comment": "", "result": ""})
    return tasks


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=Baton", "-c", "user.email=baton@localhost", *args],
                          cwd=folder, capture_output=True, text=True, errors="replace")


def prepare_folder(project):
    """A new project gets its own folder. An existing one is worked on in a separate copy."""
    stamp = time.strftime("%m%d-%H%M%S")
    path = Path(project).expanduser()
    if not path.is_absolute():
        if not re.fullmatch(r"[\w\- ]+", project):
            raise RuntimeError("Project name: letters, digits, spaces and hyphens only.")
        path = PROJECTS / project
    path = path.resolve()
    if path.exists() and (path / ".git").exists() and PROJECTS not in path.parents:
        copy = PROJECTS / f"{path.name}-copy-{stamp}"
        PROJECTS.mkdir(parents=True, exist_ok=True)
        r = git(path, "worktree", "add", "-b", f"baton/{stamp}", str(copy))
        if r.returncode:
            raise RuntimeError("Could not create a copy of the project:\n" + r.stderr)
        return copy
    if path in (Path.home(), Path(path.anchor)) or path == PROJECTS or path in PROJECTS.parents:
        raise RuntimeError("That folder is too broad. Choose a specific project folder.")
    if path.exists() and PROJECTS not in path.parents and any(path.iterdir()):
        path = copy_plain(path, stamp)
    path.mkdir(parents=True, exist_ok=True)
    if not (path / ".git").exists():
        git(path, "init", "-q")
        git(path, "commit", "-q", "--allow-empty", "-m", "start")
    # snapshot manual edits first: a skipped task is rolled back with reset --hard
    commit(path, "before run")
    return path


def copy_plain(source, stamp):
    """No git: copy it (without dependencies or secret files) and leave the original alone."""
    ignore = shutil.ignore_patterns("node_modules", ".venv", "venv", "__pycache__", ".env*", "*.pem", "*.key")
    size = 0
    for root, subdirs, files in os.walk(source):
        skipped = ignore(root, subdirs + files)
        subdirs[:] = [d for d in subdirs if d not in skipped]
        size += sum(os.lstat(os.path.join(root, f)).st_size for f in files if f not in skipped)
        if size > 500 * 1024 * 1024:
            raise RuntimeError("The folder is over 500 MB. Choose a smaller one or initialise git in it.")
    copy = PROJECTS / f"{source.name}-copy-{stamp}"
    shutil.copytree(source, copy, ignore=ignore, symlinks=True)
    git(copy, "init", "-q")
    git(copy, "add", "-A")
    git(copy, "commit", "-q", "--allow-empty", "-m", "initial state")
    return copy


def commit(folder, message):
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", message)


def attempt_task(n, t, tasks, goal, folder, note):
    """One attempt: the worker does it, the lead reviews it. Returns (accepted, comment)."""
    name = run_team[t["agent"]]["name"]
    status(f"Task {n} of {len(tasks)}: {name} is working")
    log(t["agent"], f"\n▶ {t['title']}\n")
    prompt = f"Overall goal: {goal}\n\n"
    done = [f"{i}. {x['title']} ({x['state']}): {x['result'][-800:]}" for i, x in enumerate(tasks[:n - 1], 1)
            if x["result"]]
    if done:
        prompt += "Already done by others:\n" + "\n".join(done) + "\n\n"
    prompt += f"Your task: {t['task']}\n\nWork only in the current folder. Finish with a short note on what you did and what the next agent should know."
    if run_team[t["agent"]]["engine"] == "agy":
        prompt += ("\n\nImportant: terminal commands are unavailable and will be rejected. Use only "
                   "the tools for reading, searching and editing files.")
    if note:
        prompt += f"\n\nThe previous attempt was rejected. Review comment: {note}"
    try:
        t["result"] = run_agent(t["agent"], prompt, folder)[:100000]
    except RuntimeError as e:
        log(t["agent"], f"\n[error] {e}\n")
        return False, str(e)[-600:]
    status(f"Task {n} of {len(tasks)}: {run_team[lead()]['name']} is reviewing")
    t["state"] = "review"
    git(folder, "add", "-A")
    diff = git(folder, "diff", "--cached", "--stat").stdout
    verdict = ask_boss(
        f"Review the worker's result. Task: {t['task']}\n\nTheir report:\n{t['result']}\n\n"
        f"Changed files:\n{diff or '(no changes)'}\n\nRead the files and verify.\n"
        'Format: {"ok":true or false,"comment":"short"}', folder)
    ok, comment = verdict.get("ok") is True, str(verdict.get("comment", ""))
    log(lead(), f"Task {n}: {'accepted' if ok else 'sent back'}. {comment}\n")
    return ok, comment


def do_task(n, t, tasks, goal, folder):
    """Two attempts on our own, then ask the user."""
    note = ""
    while True:
        for attempt in (1, 2):
            t["state"] = "reworking" if note else "in progress"
            ok, note = attempt_task(n, t, tasks, goal, folder, note)
            t["comment"] = note
            if ok:
                t["state"] = "done"
                return
        t["state"] = "needs you"
        status(f"Task {n} is stuck and needs your decision")
        reply = wait_user("problem", {"n": n, "title": t["title"], "comment": note})
        action = reply.get("action")
        if action == "accept":
            t["state"] = "accepted by you"
            return
        if action == "skip":
            t["state"] = "skipped"
            return
        if reply.get("note"):
            note += "\nHint from the user: " + reply["note"]
        if reply.get("agent") in run_team:
            t["agent"] = reply["agent"]


def orchestrate(goal, project):
    try:
        status("Preparing the project folder")
        folder = prepare_folder(project)
        with lock:
            state["folder"] = str(folder)
        workers = list(run_team)[1:] or [lead()]  # a lone agent does both jobs
        roster = "\n".join(f"- {i} ({run_team[i]['name']}): {run_team[i]['role'] or 'no description'}" for i in workers)
        status(f"{run_team[lead()]['name']} is planning")
        plan = ask_boss(
            f"You lead a team of AI agents. The user's goal:\n{goal}\n\n"
            f"Workers and their strengths:\n{roster}\n\nThe project folder is the current one; look at what is already there.\n"
            "Split the goal into tasks (6 at most, the fewer the better). They run one after another. "
            "Each task must make sense without this conversation. In after, list the numbers of the tasks "
            "whose results this one needs.\n"
            'Format: {"tasks":[{"agent":"worker id","title":"short","task":"detailed instructions","after":[1]}]}', folder)
        tasks = make_tasks(plan["tasks"], workers)
        if not tasks:
            raise RuntimeError("The lead returned no tasks.")
        with lock:
            state["tasks"] = tasks
        status("The plan is ready. Check it and press Start work")
        edited = wait_user("plan").get("tasks")
        if edited is not None:
            keep = [x for x in edited if 0 <= x.get("i", -1) < len(tasks) and not x.get("removed")]
            number = {x["i"] + 1: n for n, x in enumerate(keep, 1)}  # numbering after removals
            tasks = make_tasks([{**tasks[x["i"]], "agent": x.get("agent"), "task": x.get("task", ""),
                                 "after": [number[a] for a in tasks[x["i"]]["after"] if a in number]}
                                for x in keep], workers)
            with lock:
                state["tasks"] = tasks
        if not tasks:
            raise Stopped()

        for n, t in enumerate(tasks, 1):
            blocked = [a for a in t["after"] if tasks[a - 1]["state"] in ("skipped", "not run")]
            if blocked:
                t["state"], t["comment"] = "not run", f"Depends on task {blocked[0]}, which was not completed"
                continue
            do_task(n, t, tasks, goal, folder)
            if t["state"] == "skipped":  # discard unfinished work
                git(folder, "reset", "-q", "--hard")
                git(folder, "clean", "-qfd")
            else:
                commit(folder, t["title"])

        status(f"{run_team[lead()]['name']} is writing the report")
        short = [{**{k: x[k] for k in ("title", "agent", "state", "comment")}, "result": x["result"][:6000]}
                 for x in tasks]
        final = ask_boss(
            f"Goal: {goal}\nTasks and outcomes: {json.dumps(short, ensure_ascii=False)}\n\n"
            "Tell the user in plain language what was done, what failed and how to verify it. "
            "If they asked you to research or explain something, give the substance of the findings.\n"
            'Format: {"report":"text"}', folder)
        with lock:
            state["report"] = str(final.get("report", ""))
        # a copy on disk survives restarts
        answers = "".join(f"\n\n## {n}. {x['title']}\n\n{x['result']}" for n, x in enumerate(tasks, 1))
        Path(f"{folder}-report.md").write_text(f"# Lead report\n\n{state['report']}\n\n# Agent answers{answers}\n")
        good = all(x["state"] in ("done", "accepted by you") for x in tasks)
        status("Done" if good else "Finished, with unfinished tasks")
    except Stopped:
        status("Stopped")
    except Exception as e:
        status("Error")
        with lock:
            state["report"] = str(e)
    finally:
        with lock:
            state.update(running=False, phase="", problem=None)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        if not self.local():
            return self.reply(403, {"error": "forbidden"})
        if self.path == "/":
            page = (HERE / "index.html").read_text().replace("__TOKEN__", TOKEN)
            return self.reply(200, page.encode(), "text/html")
        if self.path == "/state" and self.headers.get("X-Token") == TOKEN:
            engines = {k: {"name": v["name"], "installed": bool(shutil.which(v["bin"]))} for k, v in ENGINES.items()}
            with lock:
                return self.reply(200, {**state, "team": team, "engines": engines, "models": models, "checks": checks})
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        global team
        if not self.local() or self.headers.get("X-Token") != TOKEN:
            return self.reply(403, {"error": "forbidden"})
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/stop":
            stop_flag.set()
            answered.set()
            with lock:
                running = list(procs)
            for p in running:
                kill(p)
            return self.reply(200, {"ok": True})
        if self.path == "/choose":
            return self.reply(200, {"path": choose_folder()})
        if self.path == "/search":
            return self.reply(200, {"items": search_projects(str(data.get("q", "")))})
        if self.path == "/answer":
            if state["phase"]:
                answer.update(data)
                answered.set()
            return self.reply(200, {"ok": True})
        if self.path == "/reload-models":
            load_models()
            return self.reply(200, {"ok": True})
        if self.path == "/login" and data.get("engine") in ENGINES:
            open_login(data["engine"])
            return self.reply(200, {"ok": True})
        if self.path in ("/team", "/check") and state["running"]:
            return self.reply(409, {"error": "The team cannot be changed during a run."})
        if self.path == "/team":
            with lock:
                team = clean_team(data.get("team", []))
                CONFIG.write_text(json.dumps(team, ensure_ascii=False, indent=2))
            return self.reply(200, {"ok": True})
        if self.path == "/check":
            check_agent(str(data.get("id", "")))
            return self.reply(200, {"ok": True})
        if self.path == "/start":
            goal, project = data.get("goal", "").strip(), data.get("project", "").strip()
            active = {a["id"]: dict(a) for n, a in enumerate(team) if a["on"] or n == 0}
            if not (goal and project):
                return self.reply(400, {"error": "Set a project and a goal."})
            with lock:
                if state["running"]:
                    return self.reply(409, {"error": "A run is already in progress."})
                state.update(running=True, phase="", problem=None, tasks=[], report="", folder="",
                             status="Starting", logs={}, busy={})
            run_team.clear()
            run_team.update(active)
            stop_flag.clear()
            threading.Thread(target=orchestrate, args=(goal, project), daemon=True).start()
            return self.reply(200, {"ok": True})
        self.reply(404, {"error": "not found"})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=load_models, daemon=True).start()
    url = f"http://127.0.0.1:{PORT}/"
    print(f"Baton is running: {url}\nPress Ctrl+C to stop.")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for p in list(procs):
            kill(p)
