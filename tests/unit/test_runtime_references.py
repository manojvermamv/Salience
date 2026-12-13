"""Check the image's migration tools without starting a deployment."""

from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[2]


def test_smoke_discovers_alembic_configuration_from_image_python():
    script = (ROOT / "scripts/smoke-single-host.sh").read_text()
    function = script.split("verify_migrations() {", 1)[1].split("\n}", 1)[0]
    commands = """
compose() {
    case "$3" in
        postgres) echo test_revision ;;
        api)
            shift 3
            if [[ $1 == python ]]; then
                "$@"
            elif [[ $1 == alembic && $2 == -c && $3 == /fixture/lib/alembic.ini && $4 == heads ]]; then
                echo 'test_revision (head)'
            else
                return 1
            fi ;;
    esac
}
python() {
    [[ "$*" == *sysconfig* ]] || return 1
    echo /fixture/lib
}
"""
    result = subprocess.run(
        ["bash", "-ec", commands + "\nverify_migrations() {" + function + "\n}\nverify_migrations"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "test_revision"
