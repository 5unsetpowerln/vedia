#!/usr/bin/env python3
"""Check that vedia's rules actually stop what they forbid, in a throwaway project that depends on no subject."""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

VEDIA_DIR = Path(__file__).resolve().parent
BASE_CONFIG = {"max_actions_per_task": 3, "commit_trailers": []}
CONFIG = {"name": "project", "product_dirs": [], "recommendations": []}


class Project:
    """A clone of vedia with its knowledges/, in a temporary directory."""

    def __init__(self, case):
        self.root = Path(tempfile.mkdtemp(prefix="vedia-test-"))
        self.knowledges = self.root / "knowledges"
        case.addCleanup(shutil.rmtree, self.root)
        shutil.copytree(VEDIA_DIR, self.root / "vedia", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(VEDIA_DIR.parent / ".gitignore", self.root / ".gitignore")
        self.write("vedia.json", json.dumps(BASE_CONFIG))
        self.git("init", "-q", "-b", "main")
        self.identify(self.root)
        assert self.vedia("init").returncode == 0
        self.identify(self.knowledges)
        self.write("knowledges/vedia.json", json.dumps(CONFIG))
        self.commit()

    def identify(self, repo):
        self.git("config", "user.name", "test", cwd=repo)
        self.git("config", "user.email", "test@example.invalid", cwd=repo)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.root), *args], check=True, capture_output=True, text=True)

    def vedia(self, *args, stdin=""):
        return subprocess.run([sys.executable, str(self.root / "vedia/vedia.py"), *args],
                              input=stdin, capture_output=True, text=True)

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self):
        for repo in (self.root, self.knowledges):
            self.git("add", "-A", cwd=repo)
            self.git("commit", "-q", "--no-verify", "--allow-empty", "-m", "base", cwd=repo)

    def start(self, request=None, premise="none"):
        args = ["start", "--title", "title", "--premise", premise, "--hypothesis", "it works", "--prediction", "ok is printed"]
        return self.vedia(*args, *(["--request", request] if request else []))

    def end(self, comparison="match", update="none (as predicted)", evidence="none"):
        return self.vedia("end", "--result", "ok was printed", "--comparison", comparison, "--update", update, "--evidence", evidence)

    def record(self, top="T-0001"):
        return (self.knowledges / "tasks" / f"{top}.md").read_text()


class TaskTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)

    def test_tasks_nest_and_only_the_innermost_ends(self):
        project = self.project
        self.assertEqual(project.start(request="make it").returncode, 0)
        self.assertEqual(project.start().returncode, 0)
        self.assertEqual(project.start().returncode, 0)
        self.assertIn("Open: T-0001.1.1", project.vedia("status").stdout)
        for expected in ("T-0001.1.1", "T-0001.1", "T-0001"):
            self.assertEqual(project.end().returncode, 0)
            self.assertIn(f"## end {expected}", project.record())
        self.assertEqual(project.start(request="next").returncode, 0)
        self.assertIn("## start T-0002: title", project.record("T-0002"))

    def test_a_top_level_task_needs_a_request_and_a_subtask_must_not_have_one(self):
        project = self.project
        self.assertIn("--request", project.start().stderr)
        project.start(request="make it")
        self.assertIn("start a subtask without --request", project.start(request="another").stderr)

    def test_the_premise_is_claim_ids_or_none(self):
        result = self.project.start(request="make it", premise="what I think")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--premise", result.stderr)

    def test_ending_the_top_level_task_commits_knowledges_with_the_task(self):
        project = self.project
        project.start(request="make it")
        self.assertEqual(project.end().returncode, 0)
        message = project.git("log", "-1", "--format=%B", cwd=project.knowledges).stdout
        self.assertIn("Request: make it", message)
        self.assertIn("Task: T-0001", message)
        self.assertEqual(project.git("status", "--porcelain", cwd=project.knowledges).stdout, "")

    def test_no_update_needs_a_reason(self):
        project = self.project
        project.start(request="make it")
        self.assertIn("none (reason)", project.end(update="none").stderr)
        self.assertIn("--update", project.end(update="nothing").stderr)

    def test_a_mismatch_needs_an_update_or_a_lesson_written_during_the_task(self):
        project = self.project
        project.start(request="make it")
        self.assertIn("Update the world model", project.end(comparison="mismatch").stderr)
        mistake = "none (mistake: ran the wrong command)"
        self.assertIn("tasks/lessons.md", project.end(comparison="mismatch", update=mistake).stderr)
        time.sleep(1)
        project.write("tasks/lessons.md", "# Lessons\n\n## Run the command the hypothesis names\n")
        self.assertEqual(project.end(comparison="mismatch", update=mistake).returncode, 0)

    def test_a_wait_is_recorded_on_the_innermost_task(self):
        project = self.project
        project.start(request="make it")
        project.start()
        self.assertEqual(project.vedia("wait", "--for", "whether it looks right").returncode, 0)
        self.assertIn("## wait T-0001.1\n", project.record())
        self.assertIn("- waiting for: whether it looks right", project.record())

    def test_records_are_only_appended_to(self):
        project = self.project
        project.start(request="make it")
        project.end()
        path = project.knowledges / "tasks/T-0001.md"
        path.write_text(path.read_text().replace("make it", "made something else"))
        self.assertIn("only appended to", project.vedia("check").stderr)

    def test_a_record_written_by_hand_out_of_order_is_reported(self):
        project = self.project
        project.write("knowledges/tasks/T-0001.md", "## end T-0001\n- time: 2026-01-01T00:00:00+00:00\n")
        self.assertIn("not the innermost open task", project.vedia("status").stderr)
        self.assertNotEqual(project.start(request="make it").returncode, 0)

    def test_a_knowledges_commit_must_name_its_task(self):
        project = self.project
        project.write("knowledges/note.md", "note\n")
        project.git("add", "note.md", cwd=project.knowledges)
        rejected = subprocess.run(["git", "-C", str(project.knowledges), "commit", "-q", "-m", "note"], capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Task: T-XXXX", rejected.stderr)
        project.git("commit", "-q", "-m", "note\n\nTask: none (a test)", cwd=project.knowledges)

    def test_project_settings_must_not_hold_vedias_settings(self):
        project = self.project
        project.write("knowledges/vedia.json", json.dumps({**CONFIG, "max_actions_per_task": 5}))
        self.assertIn("max_actions_per_task", project.vedia("check").stderr)


if __name__ == "__main__":
    unittest.main()
