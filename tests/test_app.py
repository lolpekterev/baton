import http.client
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402


class TeamTest(unittest.TestCase):
    def test_any_agent_can_lead(self):
        team = app.clean_team([{"id": "codex", "engine": "codex"}])
        self.assertEqual([a["id"] for a in team], ["codex"])

    def test_every_engine_has_a_read_only_mode(self):
        for name, engine in app.ENGINES.items():
            write, read = engine["cmd"]("p", "/tmp", ""), engine["read"]("p", "/tmp", "")
            self.assertNotEqual(write, read, name)

    def test_rejects_unknown_engine_and_option_like_model(self):
        team = app.clean_team([{"id": "x", "engine": "bash"}, {"id": "y", "engine": "codex", "model": "--yolo"}])
        self.assertEqual([a["id"] for a in team], ["y"])
        self.assertEqual(team[0]["model"], "")

    def test_tasks_only_depend_on_earlier_ones(self):
        tasks = app.make_tasks([{"agent": "nobody", "after": [1, 5]}, {"after": [1]}], ["codex"])
        self.assertEqual([t["after"] for t in tasks], [[], [1]])
        self.assertEqual(tasks[0]["agent"], "codex")


class TempProjects(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        patcher = mock.patch.object(app, "PROJECTS", self.root / "projects")
        patcher.start()
        self.addCleanup(patcher.stop)


class FolderTest(TempProjects):
    def test_plain_folder_is_copied_without_secrets(self):
        source = self.root / "site"
        source.mkdir()
        (source / "index.html").write_text("hi")
        (source / ".env").write_text("SECRET=1")
        copy = app.prepare_folder(str(source))
        self.assertNotEqual(copy, source)
        self.assertTrue((copy / "index.html").exists())
        self.assertFalse((copy / ".env").exists())
        self.assertFalse((source / ".git").exists())

    def test_manual_edits_survive_a_rollback(self):
        folder = app.prepare_folder("demo")
        (folder / "notes.txt").write_text("mine")
        app.prepare_folder("demo")
        app.git(folder, "reset", "-q", "--hard")
        app.git(folder, "clean", "-qfd")
        self.assertEqual((folder / "notes.txt").read_text(), "mine")

    def test_refuses_home_directory(self):
        with self.assertRaises(RuntimeError):
            app.prepare_folder(str(Path.home()))


class ApplyTest(TempProjects):
    def make(self, use_git=False):
        source = self.root / "site"
        source.mkdir()
        (source / "a.txt").write_text("old")
        (source / "gone.txt").write_text("bye")
        if use_git:
            app.git(source, "init", "-q")
            app.commit(source, "first")
        copy = app.prepare_folder(str(source))
        (copy / "a.txt").write_text("new")
        (copy / "gone.txt").unlink()
        (copy / "sub").mkdir()
        (copy / "sub" / "b.txt").write_text("added")
        app.commit(copy, "work")
        return source, copy

    def test_apply_and_undo(self):
        for use_git in (False, True):
            with self.subTest(git=use_git):
                source, copy = self.make(use_git)
                self.assertEqual({f["path"]: f["status"] for f in app.changed_files(copy)},
                                 {"a.txt": "changed", "gone.txt": "deleted", "sub/b.txt": "new"})
                self.assertEqual(app.apply_result(str(copy)), 3)
                self.assertEqual((source / "a.txt").read_text(), "new")
                self.assertFalse((source / "gone.txt").exists())
                self.assertEqual((source / "sub/b.txt").read_text(), "added")
                self.assertEqual(app.changed_files(copy), [])
                app.undo_result(str(copy))
                self.assertEqual((source / "a.txt").read_text(), "old")
                self.assertEqual((source / "gone.txt").read_text(), "bye")
                self.assertFalse((source / "sub/b.txt").exists())
                self.assertEqual(len(app.changed_files(copy)), 3)
                app.shutil.rmtree(source)

    def test_newer_user_edits_block_apply(self):
        source, copy = self.make()
        (source / "a.txt").write_text("mine")
        with self.assertRaisesRegex(RuntimeError, "a.txt"):
            app.apply_result(str(copy))
        self.assertEqual((source / "a.txt").read_text(), "mine")
        self.assertTrue((source / "gone.txt").exists())
        self.assertFalse((source / "sub").exists())

    def test_edits_after_apply_block_undo(self):
        source, copy = self.make()
        app.apply_result(str(copy))
        (source / "a.txt").write_text("mine")
        with self.assertRaises(RuntimeError):
            app.undo_result(str(copy))
        self.assertEqual((source / "a.txt").read_text(), "mine")
        self.assertFalse((source / "gone.txt").exists())

    def test_links_leading_outside_are_refused(self):
        source, copy = self.make()
        outside = self.root / "outside"
        outside.mkdir()
        (source / "sub").symlink_to(outside)
        with self.assertRaises(RuntimeError):
            app.apply_result(str(copy))
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual((source / "a.txt").read_text(), "old")

    def test_failed_write_rolls_back(self):
        source, copy = self.make()
        real, calls = app.put, []

        def broken(target, content, executable=None):
            calls.append(target)
            if len(calls) == 2:
                raise OSError("disk full")
            real(target, content, executable)

        with mock.patch.object(app, "put", broken), self.assertRaisesRegex(RuntimeError, "disk full"):
            app.apply_result(str(copy))
        self.assertEqual((source / "a.txt").read_text(), "old")
        self.assertEqual((source / "gone.txt").read_text(), "bye")


FAKE_CLAUDE = """#!{python}
import sys
prompt = sys.argv[-1]
if "Split the goal" in prompt:
    print('{{"tasks":[{{"agent":"codex","title":"write","task":"create out.txt"}}]}}')
elif "Review the worker" in prompt:
    print('{{"ok":true,"comment":"fine"}}')
elif "Tell the user" in prompt:
    print('{{"report":"all good"}}')
else:
    open("out.txt", "w").write("done")
    print("created out.txt")
"""
FAKE_CODEX = """#!{python}
open("out.txt", "w").write("done")
print("created out.txt")
"""


class RunTest(unittest.TestCase):
    def test_plan_work_review_report(self):
        self.run_team_on_fakes(("claude", "codex"))

    def test_a_lone_agent_plans_works_and_reviews(self):
        self.run_team_on_fakes(("claude",))

    def run_team_on_fakes(self, engines):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name, code in (("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX)):
                (root / name).write_text(code.format(python=sys.executable))
                (root / name).chmod(0o755)
            team = {e: {"id": e, "name": e, "engine": e, "model": "", "role": ""} for e in engines}
            with mock.patch.dict(os.environ, {"PATH": f"{root}{os.pathsep}{os.environ['PATH']}"}), \
                    mock.patch.object(app, "PROJECTS", root / "projects"), \
                    mock.patch.dict(app.run_team, team, clear=True):
                app.stop_flag.clear()
                run = threading.Thread(target=app.orchestrate, args=("make a file", "demo"), daemon=True)
                run.start()
                for _ in range(200):
                    if app.state["phase"] == "plan":
                        break
                    time.sleep(0.05)
                app.answered.set()
                run.join(timeout=30)
                self.assertEqual(app.state["status"], "Done", app.state["report"])
                self.assertEqual(app.state["report"], "all good")
                self.assertEqual((root / "projects" / "demo" / "out.txt").read_text(), "done")
                self.assertEqual(app.read_json("history.json", [])[0]["goal"], "make a file")


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.port = self.server.server_address[1]
        patcher = mock.patch.object(app, "PORT", self.port)
        patcher.start()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, headers=headers or {})
        response = conn.getresponse()
        response.read()
        conn.close()
        return response

    def test_access_rules(self):
        page = self.request("GET", "/")
        self.assertEqual((page.status, page.getheader("X-Frame-Options")), (200, "DENY"))
        self.assertEqual(self.request("GET", "/state").status, 404)
        self.assertEqual(self.request("GET", "/state", {"X-Token": app.TOKEN}).status, 200)
        for path in ("/stop", "/apply", "/undo", "/install", "/quit"):
            self.assertEqual(self.request("POST", path).status, 403)
        self.assertEqual(self.request("GET", "/history").status, 404)
        self.assertEqual(self.request("GET", "/", {"Host": "evil.example"}).status, 403)


if __name__ == "__main__":
    unittest.main()
