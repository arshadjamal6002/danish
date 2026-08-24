"""Single-run EnergyPlus executor for the optimization prototype."""

from __future__ import annotations

import argparse
import re
import subprocess
import time
from pathlib import Path

from config import (
    ENERGYPLUS_EXE,
    PROJECT_ROOT,
    READVARS_ESO_EXE,
    resolve_energyplus_home,
    resolve_executable,
)
from progress_log import tech_print

SUCCESS_MARKER = "EnergyPlus Completed Successfully"
ERROR_PATTERNS = (
    re.compile(r"\*\*\s*Fatal\s*\*\*", re.IGNORECASE),
    re.compile(r"\*\*\s*Severe\s*\*\*", re.IGNORECASE),
)


def _energyplus_exe() -> Path:
    home = resolve_energyplus_home()
    return resolve_executable(
        "energyplus",
        [home / "energyplus.exe", ENERGYPLUS_EXE],
    )


def _readvars_exe() -> Path:
    home = resolve_energyplus_home()
    return resolve_executable(
        "ReadVarsESO",
        [
            home / "PostProcess" / "ReadVarsESO.exe",
            READVARS_ESO_EXE,
        ],
    )


def parse_err_file(err_path: Path) -> tuple[bool, list[str]]:
    """Return success flag and any fatal/severe error lines from eplusout.err."""
    if not err_path.is_file():
        return False, [f"Missing error file: {err_path}"]

    text = err_path.read_text(encoding="utf-8", errors="replace")
    success = SUCCESS_MARKER in text
    error_lines = [
        line.strip()
        for line in text.splitlines()
        if any(pattern.search(line) for pattern in ERROR_PATTERNS)
    ]
    return success, error_lines


def convert_output_to_csv(output_dir: Path, stem: str) -> Path | None:
    """Convert eplusout.eso or eplusout.mtr to CSV via ReadVarsESO."""
    source = output_dir / stem
    if not source.is_file():
        return None

    csv_path = output_dir / f"{stem}.csv"
    readvars = _readvars_exe()
    # ReadVarsESO is interactive without an rvi file; empty rvi converts all variables.
    rvi_path = output_dir / f"{stem}.rvi"
    if not rvi_path.exists():
        rvi_path.write_text("", encoding="utf-8")

    subprocess.run(
        [str(readvars), stem, f"{stem}.rvi", f"{stem}.csv"],
        cwd=str(output_dir),
        capture_output=True,
        text=True,
        timeout=600,
        input="\n",
    )

    # ReadVarsESO names meter CSV eplusmtr.csv when converting eplusout.mtr.
    if stem == "eplusout.mtr":
        alt_csv = output_dir / "eplusmtr.csv"
        if alt_csv.is_file():
            return alt_csv
    return csv_path if csv_path.is_file() else None


def run_scenario(idf_path: str | Path, epw_path: str | Path, output_dir: str | Path) -> bool:
    """Run one EnergyPlus simulation and post-process outputs."""
    idf = Path(idf_path).resolve()
    epw = Path(epw_path).resolve()
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not idf.is_file():
        raise FileNotFoundError(f"IDF not found: {idf}")
    if not epw.is_file():
        raise FileNotFoundError(f"EPW not found: {epw}")

    exe = _energyplus_exe()
    start = time.perf_counter()
    tech_print(f"[run_energyplus] Running {exe}")
    tech_print(f"[run_energyplus] IDF: {idf}")
    tech_print(f"[run_energyplus] EPW: {epw}")
    tech_print(f"[run_energyplus] Output: {out_dir}")

    result = subprocess.run(
        [str(exe), "-w", str(epw), "-d", str(out_dir), "-r", str(idf)],
        capture_output=True,
        text=True,
        timeout=7200,
    )
    elapsed = time.perf_counter() - start

    err_path = out_dir / "eplusout.err"
    success, error_lines = parse_err_file(err_path)

    if success:
        tech_print(f"[run_energyplus] Completed successfully in {elapsed:.1f}s")
        # CSV conversion is optional; parse_results reads native .mtr/.eso directly.
        try:
            convert_output_to_csv(out_dir, "eplusout.mtr")
            convert_output_to_csv(out_dir, "eplusout.eso")
        except Exception as exc:
            tech_print(f"[run_energyplus] ReadVarsESO skipped: {exc}")
    else:
        tech_print(f"[run_energyplus] FAILED after {elapsed:.1f}s")
        if error_lines:
            tech_print("[run_energyplus] Error lines:")
            for line in error_lines[:20]:
                tech_print(f"  {line}")
        if result.stderr.strip():
            tech_print(f"[run_energyplus] stderr: {result.stderr.strip()[:2000]}")
        if result.stdout.strip():
            tech_print(f"[run_energyplus] stdout: {result.stdout.strip()[:2000]}")

    return success


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one EnergyPlus scenario (Piece 2)")
    parser.add_argument("--idf", required=True, help="Path to IDF file")
    parser.add_argument("--epw", required=True, help="Path to EPW weather file")
    parser.add_argument(
        "--out",
        default=str(PROJECT_ROOT / "baseline_run"),
        help="Output directory for EnergyPlus results",
    )
    args = parser.parse_args()

    ok = run_scenario(args.idf, args.epw, args.out)
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
