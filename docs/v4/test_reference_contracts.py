"""Cross-check mutable defaults against their consumers using the standard library."""

import ast
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]


def text(path):
    return (ROOT / path).read_text()


class References(unittest.TestCase):
    def test_deployment_defaults_match_examples_and_process_settings(self):
        example = dict(line.split("=", 1) for line in text(".env.example").splitlines()
                       if line and not line.startswith("#"))
        overlay = text("deployment/v4/compose.single-host.yaml")
        port, = re.findall(r"\$\{SELF_HOST_API_PORT:-([0-9]+)\}", overlay)
        self.assertEqual(example["SELF_HOST_API_PORT"], port)
        self.assertIn(f"| `SELF_HOST_API_PORT` | `{port}` |", text("docs/dev/self-hosting.md"))
        self.assertNotIn(f"SELF_HOST_API_PORT:-{port}", text("scripts/self-host.sh"))
        queue, = re.findall(r"\$\{WORKER_TASK_QUEUE:-([^}]+)\}", text("compose.yaml"))
        self.assertEqual(example["WORKER_TASK_QUEUE"], queue)
        self.assertNotIn(queue, text("src/salience/workflows/worker.py"))
        self.assertEqual(text("src/salience/cli.py").count('os.environ.get("SALIENCE_CONTROL_URL"'), 1)

    def test_versioned_runtime_matches_independent_launcher_contract(self):
        def pin(path, name):
            assignment, = [node for node in ast.parse(text(path)).body if isinstance(node, ast.Assign)
                           and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)]
            value = assignment.value
            return ast.literal_eval(value.args[0] if isinstance(value, ast.Call) else value)

        runtime = pin("scripts/launch-v4-publication-worker.py", "FIXED_RUNTIME_ROOT")
        self.assertEqual(runtime, pin("scripts/build_publication_worker_launch_lock.py", "TARGET_RUNTIME_ROOT"))
        for path in ("Dockerfile", "compose.yaml", "scripts/self-host.sh"):
            self.assertIn(runtime, text(path))
        self.assertNotRegex(text("Dockerfile"), r"salience-[0-9][^/\s]*\.whl")

    def test_ci_runs_offline_checks_for_active_references(self):
        workflow = text(".github/workflows/v4-documentation.yml")
        for name in ("test_repository_refs", "test_reference_contracts", "test_refresh_references",
                     "refresh_references", "test_checks"):
            self.assertIn(f"python3 docs/v4/{name}.py", workflow)
        self.assertNotIn("refresh_references.py --write", workflow)
        self.assertNotRegex(text("docs/v4/verify_repository.py"), r"api.github.com/repos/[\w.-]+/")


if __name__ == "__main__":
    unittest.main()
