"""Offline checks for the rolling inventory. Never rewrite the checkout in tests."""

import hashlib
import json
import unittest

import refresh_references as refs


class ReferenceTests(unittest.TestCase):
    def test_candidate_updates_require_a_new_review_after_qualification(self):
        for state in ("PASS_FIXTURE_ONLY", "PASS", None):
            with self.subTest(state=state), self.assertRaises(ValueError):
                refs.update_candidate({"artifact_build": state}, "new", "next")

    def test_frozen_records_and_external_files_are_rejected(self):
        for path in ("../outside", "/etc/hosts", "docs/archive/old.md", ".superpowers/sdd/old.md",
                     "docs/v4/p0-release.json", "docs/v4/audits/report.md"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                refs.validate_change(path)

    def test_derived_outputs_are_current_and_do_not_rewrite_history(self):
        outputs = refs.render()
        for path, content in outputs.items():
            self.assertEqual(hashlib.sha256(content).digest(),
                             hashlib.sha256((refs.ROOT / path).read_bytes()).digest(), path)
        matrix = json.loads(outputs[refs.MATRIX])
        audit = json.loads(outputs[refs.AUDIT])
        self.assertEqual(matrix["current_p1_follow_up"]["migration_head"],
                         audit["current_p1_follow_up"]["migration_head"])
        self.assertEqual(len(audit["files"]), audit["documentation_artifacts"])

    def test_cannot_refresh_over_edits_to_approvals_or_historical_digests(self):
        for path in (refs.REVIEW, refs.MATRIX, refs.LOCK, refs.AUDIT):
            original = (refs.ROOT / path).read_bytes()
            if path == refs.REVIEW:
                altered = b"edited" + original
            else:
                record = json.loads(original)
                record["review_status"] = "approved"
                altered = json.dumps(record).encode()
            with self.subTest(path=path), self.assertRaises(ValueError):
                refs.verify_history(path, altered)

    def test_tracked_sources_include_new_deployment_inputs_and_exclude_removed_code(self):
        paths = {"src/current.py", "deployment/v4/new.sql", "deployment/v4/optional.yaml",
                 "deployment/v4/publication-worker-launch-lock.json", "scripts/check.sh"}
        self.assertEqual(refs.source_paths(paths) - refs.BUILD_INPUTS,
                         paths - {"deployment/v4/publication-worker-launch-lock.json"})

    def test_build_inventory_cannot_remove_its_own_inputs(self):
        paths = {"Dockerfile", "pyproject.toml", "compose.yaml", ".dockerignore",
                 "compose.p0.yaml", ".env.example", "alembic.ini"}
        self.assertTrue(paths <= refs.source_paths(paths))

    def test_audit_cannot_reclassify_or_rehash_protected_documents(self):
        for field in ("sha256", "disposition"):
            audit = json.loads((refs.ROOT / refs.AUDIT).read_bytes())
            row = next(r for r in audit["files"] if r["path"].startswith("docs/archive/"))
            row[field] = "0" * 64
            with self.subTest(field=field), self.assertRaises(ValueError):
                refs.verify_history(refs.AUDIT, json.dumps(audit).encode())

    def test_historical_hash_tables_stay_byte_exact(self):
        marker = refs.MARKER
        row = "| `README.md` | `" + "0" * 64 + "` |\n"
        history = "previous\n" + row
        result = refs.handoff(history + marker + row, lambda path: "1" * 64)
        self.assertEqual(result, history + marker + row.replace("0", "1"))
        with self.assertRaises(ValueError):
            refs.handoff(history, lambda path: "1" * 64)


if __name__ == "__main__":
    unittest.main()
