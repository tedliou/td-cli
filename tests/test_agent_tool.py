import hashlib
import json
from pathlib import Path

from typer.testing import CliRunner

from td_cli import __version__
from td_cli.agent_tool import app, source_revision
from td_cli.operator_catalog import LOCKED_TOUCHDESIGNER_VERSION


def test_bundled_skill_install_is_offline_and_replacement_is_explicit(tmp_path):
    target = tmp_path / "td-cli"
    result = CliRunner().invoke(app, ["install-skill", "--destination", str(target)])
    assert result.exit_code == 0, result.output
    assert (target / "SKILL.md").is_file()
    assert (target / "references" / "sessions.md").is_file()
    (target / "SKILL.md").write_text("user edit", encoding="utf-8")
    assert CliRunner().invoke(app, ["install-skill", "--destination", str(target)]).exit_code == 1
    assert (target / "SKILL.md").read_text() == "user edit"
    result = CliRunner().invoke(app, ["install-skill", "--destination", str(target), "--replace"])
    assert result.exit_code == 0
    assert (target / "SKILL.md").read_text() != "user edit"


def test_source_revision_is_stable_across_text_checkout_line_endings(
    tmp_path: Path,
) -> None:
    lf_source = tmp_path / "lf"
    crlf_source = tmp_path / "crlf"
    lf_source.mkdir()
    crlf_source.mkdir()
    for source, newline in ((lf_source, "\n"), (crlf_source, "\r\n")):
        (source / "manifest.json").write_text(
            '{"required_files":["extension.py"]}' + newline,
            encoding="utf-8",
            newline="",
        )
        (source / "extension.py").write_text(
            f"def value():{newline}    return 1{newline}",
            encoding="utf-8",
            newline="",
        )

    assert source_revision(lf_source, ["extension.py"]) == source_revision(
        crlf_source, ["extension.py"]
    )


def test_canonical_agent_sources_pass_structural_inspection() -> None:
    result = CliRunner().invoke(app, ["inspect-source", "agent"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report == {
        "agent_version": __version__,
        "locked_touchdesigner_version": LOCKED_TOUCHDESIGNER_VERSION,
        "protocol_versions": [4],
        "required_files": [
            "extension.py",
            "socket_callbacks.py",
            "heartbeat_execute.py",
            "build_td.py",
            "operator-catalog.json",
        ],
        "valid": True,
    }


def test_inspection_rejects_source_that_does_not_match_manifest(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "agent_version": "0.1.0",
                "locked_touchdesigner_version": LOCKED_TOUCHDESIGNER_VERSION,
                "protocol_versions": [4],
                "required_files": ["missing.py"],
            }
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(app, ["inspect-source", str(tmp_path)])
    assert result.exit_code == 1
    assert "missing.py" in result.stderr


def test_artifact_inspection_ties_tox_to_current_source_revision(tmp_path: Path) -> None:
    artifact = tmp_path / "td-agent.tox"
    artifact.write_bytes(b"derived")
    manifest = json.loads(Path("agent/manifest.json").read_text(encoding="utf-8"))
    evidence = {
        "source_revision": source_revision(Path("agent"), manifest["required_files"]),
        "touchdesigner_version": LOCKED_TOUCHDESIGNER_VERSION,
        "operators": manifest["required_operators"],
        "artifact_sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
    }
    artifact.with_suffix(".tox.manifest.json").write_text(json.dumps(evidence), encoding="utf-8")

    valid = CliRunner().invoke(app, ["inspect-artifact", str(artifact), "--source", "agent"])
    assert valid.exit_code == 0, valid.output
    assert json.loads(valid.stdout)["valid"] is True

    evidence["source_revision"] = "stale"
    artifact.with_suffix(".tox.manifest.json").write_text(json.dumps(evidence), encoding="utf-8")
    stale = CliRunner().invoke(app, ["inspect-artifact", str(artifact), "--source", "agent"])
    assert stale.exit_code == 1
    assert "stale" in stale.stderr

    evidence["source_revision"] = source_revision(Path("agent"), manifest["required_files"])
    artifact.with_suffix(".tox.manifest.json").write_text(json.dumps(evidence), encoding="utf-8")
    artifact.write_bytes(b"replaced")
    damaged = CliRunner().invoke(app, ["inspect-artifact", str(artifact), "--source", "agent"])
    assert damaged.exit_code == 1
    assert "digest" in damaged.stderr

    evidence["artifact_sha256"] = hashlib.sha256(b"replaced").hexdigest()
    evidence["touchdesigner_version"] = "1999.10000"
    artifact.with_suffix(".tox.manifest.json").write_text(json.dumps(evidence), encoding="utf-8")
    other_build = CliRunner().invoke(app, ["inspect-artifact", str(artifact), "--source", "agent"])
    assert other_build.exit_code == 1
    assert f"1999.10000, not the locked {LOCKED_TOUCHDESIGNER_VERSION}" in other_build.stderr

    artifact.with_suffix(".tox.manifest.json").unlink()
    missing = CliRunner().invoke(app, ["inspect-artifact", str(artifact), "--source", "agent"])
    assert missing.exit_code == 1
    assert "missing" in missing.stderr


def test_build_instructions_pin_current_revision_and_output(tmp_path: Path) -> None:
    output = tmp_path / "td-agent.tox"
    result = CliRunner().invoke(
        app, ["build-instructions", "--output", str(output), "--source", "agent"]
    )
    manifest = json.loads(Path("agent/manifest.json").read_text(encoding="utf-8"))
    revision = source_revision(Path("agent"), manifest["required_files"])
    assert result.exit_code == 0, result.output
    assert LOCKED_TOUCHDESIGNER_VERSION in result.stdout
    assert revision in result.stdout
    assert str(output.resolve()) in result.stdout
