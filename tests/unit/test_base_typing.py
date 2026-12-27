from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_base_package_is_strictly_typed() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "src/salience/base",
            "src/salience/api/routes/base.py",
            "src/salience/api/routes/home.py",
            "src/salience/api/routes/page.py",
            "src/salience/api/routes/posts.py",
            "src/salience/api/routes/steady.py",
            "src/salience/api/routes/videos.py",
            "src/salience/api/routes/watch.py",
            "src/salience/api/sessions.py",
            "src/salience/mcp/base_answers.py",
            "src/salience/mcp/base_server.py",
            "src/salience/sdk/base.py",
            "src/salience/sdk/saving.py",
            "src/salience/base_cli.py",
            "src/salience/base_cli_commands.py",
            "src/salience/intelligence/checked_brief.py",
            "src/salience/intelligence/run_output.py",
            "src/salience/research/relevance.py",
            "src/salience/research/blame.py",
            "src/salience/research/claim_judge.py",
            "src/salience/research/naming.py",
            "src/salience/research/reserve.py",
            "src/salience/research/reserve_marks.py",
            "src/salience/research/steering.py",
            "src/salience/research/articles.py",
            "src/salience/research/checked_client.py",
            "src/salience/research/copies.py",
            "src/salience/research/origins.py",
            "src/salience/research/page_credit.py",
            "src/salience/research/page_layout.py",
            "src/salience/research/page_notices.py",
            "src/salience/research/page_parser.py",
            "src/salience/research/page_text.py",
            "src/salience/research/proof.py",
            "src/salience/research/robots.py",
            "src/salience/research/word_lists.py",
            "src/salience/research/claim_words.py",
            "src/salience/research/proving.py",
            "src/salience/research/relative_time.py",
            "src/salience/research/page_promotion.py",
            "src/salience/research/site_name.py",
            "src/salience/programs.py",
            "src/salience/studio",
            "src/salience/posting",
            "src/salience/shared",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
