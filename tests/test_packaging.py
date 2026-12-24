"""The packaging metadata agrees with the files it names: the license and
the version's single source."""

from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> dict:
    source = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(source)


def _project() -> dict:
    return _pyproject()["project"]


class TestLicense:
    def test_license_file_is_mit(self):
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        assert text.startswith("MIT License")
        assert "Permission is hereby granted, free of charge" in text

    def test_pyproject_declares_the_license_and_ships_its_file(self):
        project = _project()
        assert project["license"] == "MIT"
        assert project["license-files"] == ["LICENSE"]
        for name in project["license-files"]:
            assert (ROOT / name).is_file()

    def test_python_classifiers_start_at_the_declared_floor(self):
        project = _project()
        floor = tuple(
            int(part) for part in project["requires-python"].removeprefix(">=").split(".")
        )
        classifiers = project["classifiers"]
        assert "Programming Language :: Python :: 3" in classifiers
        versions = [
            tuple(int(part) for part in entry.rsplit(":: ", 1)[1].split("."))
            for entry in classifiers
            if entry.startswith("Programming Language :: Python :: 3.")
        ]
        assert floor in versions
        assert all(version >= floor for version in versions)


class TestVersion:
    def test_version_is_declared_once(self):
        pyproject = _pyproject()
        assert "version" not in pyproject["project"]
        assert pyproject["project"]["dynamic"] == ["version"]
        version_file = pyproject["tool"]["hatch"]["version"]["path"]
        text = (ROOT / version_file).read_text(encoding="utf-8")
        assert re.search(r'^__version__ = "\d+\.\d+\.\d+"$', text, re.MULTILINE)
