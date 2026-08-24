"""Shared configuration for the EnergyPlus optimization prototype."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

# EnergyPlus 9.4.0 install (override with ENERGYPLUS_HOME env var).
DEFAULT_ENERGYPLUS_HOME = Path("F:/")
ENERGYPLUS_HOME = Path(os.environ.get("ENERGYPLUS_HOME", DEFAULT_ENERGYPLUS_HOME))

ENERGYPLUS_EXE = ENERGYPLUS_HOME / "energyplus.exe"
IDD_FILE = ENERGYPLUS_HOME / "Energy+.idd"
READVARS_ESO_EXE = ENERGYPLUS_HOME / "PostProcess" / "ReadVarsESO.exe"

BASE_IDF = PROJECT_ROOT / "Type II Quarter.idf"

# IDFs with parametric edits wired in modify_idf.py (object names match).
PARAMETRIC_IDF_NAMES = frozenset({"Type II Quarter.idf"})


def list_project_idfs() -> list[Path]:
    """Return .idf files in the project root (excludes trial output folders)."""
    return sorted(PROJECT_ROOT.glob("*.idf"))


def idf_supports_parametric_edits(idf_path: Path) -> bool:
    return idf_path.name in PARAMETRIC_IDF_NAMES


def resolve_energyplus_home() -> Path:
    """Return EnergyPlus install directory, raising if not found."""
    if not ENERGYPLUS_EXE.is_file():
        raise FileNotFoundError(
            f"energyplus.exe not found at {ENERGYPLUS_EXE}. "
            "Set ENERGYPLUS_HOME to your install directory (e.g. F:\\)."
        )
    if not IDD_FILE.is_file():
        raise FileNotFoundError(f"Energy+.idd not found at {IDD_FILE}")
    return ENERGYPLUS_HOME


def resolve_executable(name: str, candidates: list[Path]) -> Path:
    """Return the first existing executable from candidates."""
    for path in candidates:
        if path.is_file():
            return path
    which = shutil.which(name)
    if which:
        return Path(which)
    raise FileNotFoundError(f"{name} not found. Checked: {candidates}")
