import os
import sys
from pathlib import Path

import pytest

from agent_cognition import history, measure, process, programs

ENDING = ".exe" if sys.platform == "win32" else ""


def program(folder: Path, name: str = "gh") -> str:
    folder.mkdir(exist_ok=True)
    place = folder / f"{name}{ENDING}"
    place.write_bytes(b"")
    place.chmod(0o755)
    return str(place)


def test_a_program_in_the_current_folder_is_never_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows looks there first, and there can be a project that nobody trusts."""
    planted = tmp_path / "project"
    for name in ("gh", "git"):
        program(planted, name)
    program(planted / "tools")
    monkeypatch.chdir(planted)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "tools", str(tmp_path / "none")]))
    assert programs.find("gh") is None
    with pytest.raises(measure.MeasureError, match="gh is needed"):
        measure.github("repos/some/thing")
    with pytest.raises(history.HistoryError, match="git is needed"):
        history.History(planted, "main")
    real = program(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=os.pathsep)
    assert programs.find("gh") == real


def test_what_is_no_program_is_passed_over(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a" / f"gh{ENDING}").mkdir(parents=True)
    second = program(tmp_path / "b")
    third = program(tmp_path / "c d")
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "a"), str(tmp_path / "b"), f'"{tmp_path / "c d"}"']))
    assert programs.find("gh") == second
    if sys.platform != "win32":
        os.chmod(second, 0o644)
        assert programs.find("gh") == third


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows tells programs by their endings")
def test_the_endings_of_programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "tool.cmd").write_bytes(b"")
    (tmp_path / "here.exe").write_bytes(b"")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    for name in ("tool", "tool.cmd"):
        assert (process.find(name, tmp_path) or "").casefold() == str(tmp_path / "tool.cmd").casefold()
    monkeypatch.setenv("PATH", "")
    monkeypatch.chdir(tmp_path)
    assert process.find("here", tmp_path) is None  # it lies in the current folder
    assert (process.find("./here", tmp_path) or "").casefold() == str(tmp_path / "here.exe").casefold()


def test_a_path_starts_from_the_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = program(tmp_path / "bin", "tool")
    monkeypatch.setenv("PATH", "")
    for path in (f"bin/tool{ENDING}", real):
        assert process.find(path, tmp_path) == real
    assert process.find("./tool", tmp_path) is None
    assert process.find("bin/", tmp_path) is None


def test_what_is_not_there(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", os.pathsep.join(os.get_exec_path()))
    assert programs.find("no-such-program") is None
