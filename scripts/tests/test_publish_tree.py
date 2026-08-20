"""Tests for the public-tree build (Phase 313.3.5 / 313.DoD.5).

Invokes the REAL publish tree builder via subprocess (no mocks, no stubs):
the published Makefile must be byte-identical to the private repo's
``Makefile.core`` so ``make quickstart`` behaves identically from a fresh
public clone. The tree is built from the git INDEX exactly as
``publish_public.sh`` ships it.
"""

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PUBLISH_TREE_SH = REPO_ROOT / "scripts" / "publish_tree.sh"


def _build_tree(out_dir: Path) -> Path:
    """Run the real tree builder (exclusion filter + checkout-index +
    overlay + sanitize) into ``out_dir``."""
    replace_file = out_dir.parent / "replace.txt"
    subprocess.run(
        [str(REPO_ROOT / "venv" / "bin" / "python"), "scripts/build_replace_text.py", "--out", str(replace_file)],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [
            "bash",
            "-c",
            f'source "{PUBLISH_TREE_SH}" && build_publish_tree "{out_dir}" "{replace_file}"',
        ],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return out_dir


@pytest.fixture(scope="module")
def built_tree(tmp_path_factory):
    """Build the publish tree once per module — the build is ~12k files."""
    return _build_tree(tmp_path_factory.mktemp("publish") / "tree")


def test_published_makefile_is_byte_identical_to_makefile_core(built_tree):
    """The public Makefile is Makefile.core — single source of truth."""
    assert (built_tree / "Makefile").read_bytes() == (
        REPO_ROOT / "Makefile.core"
    ).read_bytes()


def test_no_stale_makefile_duplicate_in_overlay():
    """The hand-maintained overlay Makefile drifted (stale quickstart);
    the duplicate must not exist anymore."""
    assert not (REPO_ROOT / "scripts" / "publish_public_overlay" / "Makefile").exists()


def test_core_files_ship_and_paid_layer_is_absent(built_tree):
    for rel in (
        "docker-compose.yml",
        "docker-compose.core.yml",
        "docker-compose.test.yml",
        "docker-compose.test.core.yml",
        "requirements-core.txt",
        "scripts/make_dev_env.py",
        "scripts/publish_tree.sh",
        "helm/community/Chart.yaml",
        # Bind-mounted by the compose stacks — a missing re-include
        # negation here is a boot failure (313.DoD.5 round 4).
        "infrastructure/traefik/traefik.yml",
        "infrastructure/traefik/traefik.core.yml",
        "infrastructure/traefik/dynamic/routes.yml",
        "infrastructure/postgres/02-pg-hba-host.sh",
        # Test-stack observability mounts (public-clone make test-core).
        "monitoring/prometheus/prometheus-test.yml",
        "monitoring/prometheus/alerts.yml",
        "monitoring/grafana/dashboards/",
        "monitoring/alertmanager/alertmanager-test.yml",
        # GUARD-313.H — both boundary files must ship so the public CI can
        # run the guard gate.
        "scripts/core_boundary_allowlist.txt",
        "scripts/core_guard_exceptions.txt",
    ):
        assert (built_tree / rel).exists(), f"{rel} missing from publish tree"
    assert not (built_tree / "hub" / "apps" / "marketplace").exists()
    assert not (built_tree / "hub" / "apps" / "baas").exists()


def test_quickstart_uses_core_overlay_and_env_bootstrap(built_tree):
    makefile = (built_tree / "Makefile").read_text()
    assert "docker-compose.core.yml" in makefile
    assert "make_dev_env.py" in makefile
    # The stale quickstart referenced a nonexistent `redis` service.
    assert "docker compose up -d postgres redis minio" not in makefile


def test_rebuild_overwrites_stale_docker_created_directories(tmp_path_factory):
    """A previous stack boot bind-mounts files OUT of the tree; when the
    source is missing docker creates a DIRECTORY there. Rebuilding into
    that same directory must produce files again (313.DoD.5 quickstart
    churn root cause — traefik read '/etc/traefik/traefik.yml: is a
    directory' after a poisoned rebuild)."""
    out = tmp_path_factory.mktemp("poisoned") / "tree"
    poison = out / "infrastructure" / "traefik" / "traefik.yml"
    poison.mkdir(parents=True)  # docker-created directory, not a file
    assert poison.is_dir()
    tree = _build_tree(out)
    assert (tree / "infrastructure" / "traefik" / "traefik.yml").is_file()
    assert (tree / "infrastructure" / "traefik" / "dynamic").is_dir()
    assert list((tree / "infrastructure" / "traefik" / "dynamic").iterdir())
