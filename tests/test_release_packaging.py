from __future__ import annotations

import hashlib
import json
import shutil
import ssl
import zipfile
from pathlib import Path

import pytest

from td_cli.agent_artifact import source_revision
from td_cli.licensing import license_files
from td_cli.operator_catalog import LOCKED_TOUCHDESIGNER_VERSION
from td_cli.release import RELEASE_VERSION, package_release, validate_agent_artifact


def test_release_build_refuses_unreviewed_native_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ssl, "OPENSSL_VERSION", "OpenSSL unreviewed")
    with pytest.raises(ValueError, match="Python runtime changed"):
        license_files(Path("."), check_runtime=True)


# td is one native exe; the Python executables are PyInstaller onedir bundles, so no
# invocation pays a onefile extraction.
RUNTIME_FILES_BY_BUNDLE = {
    "td": (),
    **{
        name: (f"{name}-runtime/base_library.zip", f"{name}-runtime/python311.dll")
        for name in ("td-daemon", "td-agent")
    },
}


def _write_executables(root: Path) -> None:
    for bundle, runtime in RUNTIME_FILES_BY_BUNDLE.items():
        for name in (f"{bundle}.exe", *runtime):
            path = root / bundle / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())


def _write_agent(root: Path, *, tox: bytes = b"tox") -> Path:
    """The canonical Agent sources with a current committed artifact under ``root/agent``."""
    source = root / "agent"
    manifest = json.loads(Path("agent/manifest.json").read_text(encoding="utf-8"))
    (source / "artifact").mkdir(parents=True)
    for name in ("manifest.json", *manifest["required_files"]):
        shutil.copyfile(Path("agent") / name, source / name)
    (source / "artifact/td-agent.tox").write_bytes(tox)
    (source / "artifact/td-agent.tox.manifest.json").write_text(
        json.dumps(
            {
                "artifact_sha256": hashlib.sha256(tox).hexdigest(),
                "operators": manifest["required_operators"],
                "source_revision": source_revision(source, manifest["required_files"]),
                "touchdesigner_version": manifest["locked_touchdesigner_version"],
            }
        ),
        encoding="utf-8",
    )
    return source


def test_release_packaging_creates_the_four_root_layouts_and_sorted_checksums(
    tmp_path: Path,
) -> None:
    executables = tmp_path / "bin"
    output = tmp_path / "dist"
    executables.mkdir()
    _write_executables(executables)
    agent = _write_agent(tmp_path)

    artifacts = package_release(
        executables, agent, output, source_epoch=1_700_000_000, source_commit="a" * 40
    )
    first_digests = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in artifacts}
    repeated = package_release(
        executables, agent, output, source_epoch=1_700_000_000, source_commit="a" * 40
    )
    assert {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in repeated
    } == first_digests

    version = RELEASE_VERSION
    assert [path.name for path in artifacts] == [
        f"td-agent-cli-v{version}-windows-x86_64.zip",
        f"td-agent-component-v{version}-td{LOCKED_TOUCHDESIGNER_VERSION}.zip",
        f"td-daemon-v{version}-windows-x86_64.zip",
        f"td-v{version}-windows-x86_64.zip",
    ]
    expected_entries = {
        artifacts[0].name: ["td-agent.exe", *RUNTIME_FILES_BY_BUNDLE["td-agent"]],
        artifacts[1].name: ["manifest.json", "td-agent.tox"],
        artifacts[2].name: ["td-daemon.exe", *RUNTIME_FILES_BY_BUNDLE["td-daemon"]],
        artifacts[3].name: ["td.exe", *RUNTIME_FILES_BY_BUNDLE["td"]],
    }
    for archive in artifacts:
        with zipfile.ZipFile(archive) as opened:
            notices = license_files(Path("."))
            assert opened.namelist() == sorted(expected_entries[archive.name] + list(notices))
            for name, source in notices.items():
                assert opened.read(name) == source.read_bytes()
            assert {item.date_time for item in opened.infolist()} == {(2023, 11, 14, 22, 13, 20)}
            assert {item.create_system for item in opened.infolist()} == {0}

    with zipfile.ZipFile(artifacts[1]) as component:
        assert component.read("td-agent.tox") == b"tox"
        manifest = json.loads(component.read("manifest.json"))
    assert manifest["agent_version"] == version
    assert manifest["locked_touchdesigner_version"] == LOCKED_TOUCHDESIGNER_VERSION
    assert manifest["source_commit"] == "a" * 40
    assert manifest["artifact_sha256"] == hashlib.sha256(b"tox").hexdigest()

    checksum_lines = (output / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert [line.split("  ")[1] for line in checksum_lines] == sorted(expected_entries)
    assert all(len(line.split("  ")[0]) == 64 for line in checksum_lines)
    install = (output / "install.ps1").read_text(encoding="utf-8")
    assert "__VERSION__" not in install and "__TOUCHDESIGNER_VERSION__" not in install
    assert f"td-agent-component-v$Version-td{LOCKED_TOUCHDESIGNER_VERSION}.zip" in install
    assert f"'{version}'" in install
    assert (output / "uninstall.ps1").is_file()


@pytest.mark.parametrize(
    "damage", ["missing", "changed", "stale-lock", "stale-cargo-lock", "stale-toolchain"]
)
def test_release_refuses_incomplete_or_stale_licenses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    (tmp_path / "native/td").mkdir(parents=True)
    for name in (
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "uv.lock",
        "native/td/Cargo.lock",
        "native/td/rust-toolchain.toml",
    ):
        shutil.copyfile(name, tmp_path / name)
    shutil.copytree("LICENSES", tmp_path / "LICENSES")
    _write_executables(tmp_path)
    agent = _write_agent(tmp_path)
    damaged = tmp_path / "LICENSES/runtime__CPython__LICENSE.txt"
    if damage == "missing":
        damaged.unlink()
    elif damage == "changed":
        damaged.write_text("removed upstream notice", encoding="utf-8")
    elif damage == "stale-lock":
        lock = tmp_path / "uv.lock"
        lock.write_text(
            lock.read_text(encoding="utf-8").replace('name = "bidict"', 'name = "new-dependency"'),
            encoding="utf-8",
        )
    elif damage == "stale-cargo-lock":
        lock = tmp_path / "native/td/Cargo.lock"
        lock.write_text(
            lock.read_text(encoding="utf-8").replace('name = "itoa"', 'name = "new-crate"'),
            encoding="utf-8",
        )
    else:
        toolchain = tmp_path / "native/td/rust-toolchain.toml"
        toolchain.write_text(
            toolchain.read_text(encoding="utf-8").replace("1.99.1", "1.100.0"), encoding="utf-8"
        )
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="license"):
        package_release(tmp_path, agent, tmp_path / "output", source_epoch=1_700_000_000)
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("source", "stale relative to canonical source"),
        ("build", "not the locked"),
        ("bytes", "digest does not match"),
        ("missing", "missing"),
    ],
)
def test_release_refuses_a_stale_or_changed_committed_agent(
    tmp_path: Path, damage: str, message: str
) -> None:
    _write_executables(tmp_path)
    agent = _write_agent(tmp_path)
    evidence_path = agent / "artifact/td-agent.tox.manifest.json"
    if damage == "source":
        extension = agent / "extension.py"
        extension.write_text(extension.read_text(encoding="utf-8") + "# edited\n", "utf-8")
    elif damage == "build":
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        evidence_path.write_text(json.dumps({**evidence, "touchdesigner_version": "1999.1"}))
    elif damage == "bytes":
        (agent / "artifact/td-agent.tox").write_bytes(b"rebuilt elsewhere")
    else:
        evidence_path.unlink()

    with pytest.raises(ValueError, match=message):
        package_release(tmp_path, agent, tmp_path / "output", source_epoch=1_700_000_000)
    assert not (tmp_path / "output").exists()


def test_a_current_artifact_passes_regardless_of_line_endings(tmp_path: Path) -> None:
    agent = _write_agent(tmp_path)
    extension = agent / "extension.py"
    lf = extension.read_bytes().replace(b"\r\n", b"\n")
    extension.write_bytes(lf.replace(b"\n", b"\r\n"))

    evidence = validate_agent_artifact(agent / "artifact/td-agent.tox", agent)
    assert evidence["touchdesigner_version"] == LOCKED_TOUCHDESIGNER_VERSION


@pytest.mark.parametrize("bundle", ["td-daemon", "td-agent"])
def test_release_refuses_an_executable_without_its_onedir_runtime(
    tmp_path: Path, bundle: str
) -> None:
    _write_executables(tmp_path)
    agent = _write_agent(tmp_path)
    shutil.rmtree(tmp_path / bundle / f"{bundle}-runtime")

    with pytest.raises(ValueError, match=f"{bundle}-runtime"):
        package_release(tmp_path, agent, tmp_path / "output", source_epoch=1_700_000_000)


def test_release_ships_only_the_native_td_exe(tmp_path: Path) -> None:
    _write_executables(tmp_path)
    agent = _write_agent(tmp_path)
    leftover = tmp_path / "td/td-runtime/python311.dll"
    leftover.parent.mkdir()
    leftover.write_bytes(b"stale PyInstaller runtime")

    artifacts = package_release(tmp_path, agent, tmp_path / "output", source_epoch=1_700_000_000)

    td = next(path for path in artifacts if path.name.startswith("td-v"))
    with zipfile.ZipFile(td) as opened:
        assert [name for name in opened.namelist() if not name.startswith("LICENSE")] == [
            "THIRD_PARTY_NOTICES.md",
            "td.exe",
        ]


def test_release_refuses_a_missing_native_td(tmp_path: Path) -> None:
    _write_executables(tmp_path)
    agent = _write_agent(tmp_path)
    (tmp_path / "td/td.exe").unlink()

    with pytest.raises(ValueError, match="td.exe"):
        package_release(tmp_path, agent, tmp_path / "output", source_epoch=1_700_000_000)
