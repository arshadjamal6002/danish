"""Results parser for the optimization prototype."""

from __future__ import annotations

import argparse
import math
import re
from pathlib import Path

import pandas as pd

from config import PROJECT_ROOT

SITE_ENERGY_METERS = ("Electricity:Facility", "NATURALGAS:Facility")

# Verified against Chandigarh trials: EnergyPlus reports true zeros for this
# variable (HVAC meets setpoints within OutputControl:ReportingTolerances 1.11 C).
# Kept only for debug / comparison — NOT used as the optimization objective.
SETPOINT_NOT_MET_VARIABLE = "Zone Cooling Setpoint Not Met While Occupied Time"

# Second objective: facility ASHRAE 55-2004 uncomfortable occupied hours.
# Source: eplustbl.csv (Annual Building Utility Performance Summary).
ASHRAE55_LABEL = "Time Not Comfortable Based on Simple ASHRAE 55-2004"

SITE_ENERGY_SECTION = "Site and Source Energy"
END_USES_SECTION = "End Uses"


def _read_eplustbl_lines(output_dir: Path) -> list[str]:
    csv_path = output_dir / "eplustbl.csv"
    if not csv_path.is_file():
        raise FileNotFoundError(f"eplustbl.csv not found in {output_dir}")
    return csv_path.read_text(encoding="utf-8", errors="replace").splitlines()


def _section_lines(lines: list[str], section_title: str, stop_titles: set[str]) -> list[str]:
    """Return raw CSV lines belonging to a named eplustbl section."""
    collecting = False
    section_rows: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped == section_title:
            collecting = True
            continue
        if not collecting:
            continue
        if stripped in stop_titles:
            break
        if not stripped:
            continue
        section_rows.append(line)
    return section_rows


def _parse_csv_row(line: str) -> list[str]:
    return [part.strip() for part in line.split(",")]


def extract_energy_report(output_dir: str | Path) -> dict:
    """Parse Site/Source Energy and End Uses tables from eplustbl.csv."""
    lines = _read_eplustbl_lines(Path(output_dir))

    site_rows: list[dict[str, float | str]] = []
    for line in _section_lines(
        lines,
        SITE_ENERGY_SECTION,
        {
            "Site to Source Energy Conversion Factors",
            END_USES_SECTION,
            "Building Area",
        },
    ):
        parts = _parse_csv_row(line)
        if len(parts) < 3 or not parts[1] or parts[1].startswith("Total Energy"):
            continue
        try:
            site_rows.append(
                {
                    "name": parts[1],
                    "total_kwh": float(parts[2]),
                    "kwh_per_total_area": float(parts[3]) if len(parts) > 3 else 0.0,
                    "kwh_per_conditioned_area": float(parts[4]) if len(parts) > 4 else 0.0,
                }
            )
        except ValueError:
            continue

    end_use_rows: list[dict[str, float | str]] = []
    for line in _section_lines(
        lines,
        END_USES_SECTION,
        {"End Uses By Subcategory", "Note:"},
    ):
        parts = _parse_csv_row(line)
        if len(parts) < 3 or not parts[1]:
            continue
        if parts[1].startswith("Electricity"):
            continue
        if all(not part for part in parts[1:]):
            continue
        try:
            end_use_rows.append(
                {
                    "name": parts[1],
                    "electricity_kwh": float(parts[2]),
                    "natural_gas_kwh": float(parts[3]) if len(parts) > 3 else 0.0,
                }
            )
        except ValueError:
            continue

    # Drop blank separator rows between data and Total End Uses.
    end_use_rows = [row for row in end_use_rows if row["name"]]

    if not site_rows and not end_use_rows:
        raise ValueError(f"Could not parse energy report tables from {output_dir}")

    return {"site_energy": site_rows, "end_uses": end_use_rows}


def _parse_output_dictionary(path: Path) -> dict[int, str]:
    """Map EnergyPlus output variable indices to descriptive header text."""
    mapping: dict[int, str] = {}
    if not path.is_file():
        return mapping

    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip() == "End of Data Dictionary":
            break
        match = re.match(r"^(\d+),\d+,(.+)$", line.strip())
        if match:
            mapping[int(match.group(1))] = match.group(2)
    return mapping


def _parse_runperiod_values(
    path: Path, needle: str, *, debug: bool = False
) -> tuple[float, dict]:
    """Sum run-period values from an ESO/MTR file for headers containing needle."""
    debug_info: dict = {
        "file": str(path),
        "needle": needle,
        "indices_found": [],
        "sample_lines": [],
        "n_values_read": 0,
    }
    if not path.is_file():
        return 0.0, debug_info

    dictionary = _parse_output_dictionary(path)
    target_indices = {
        index
        for index, header in dictionary.items()
        if needle.lower() in header.lower() and "runperiod" in header.lower()
    }
    debug_info["indices_found"] = sorted(target_indices)
    debug_info["n_indices"] = len(target_indices)
    if sample_headers := [
        (i, dictionary[i]) for i in sorted(target_indices)[:3]
    ]:
        debug_info["sample_headers"] = sample_headers

    if not target_indices:
        return 0.0, debug_info

    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    data_started = False
    total = 0.0
    n_read = 0

    for line in lines:
        stripped = line.strip()
        if stripped == "End of Data Dictionary":
            data_started = True
            continue
        if not data_started:
            continue
        if stripped.startswith("5,"):
            continue

        match = re.match(r"^(\d+),(.+)$", stripped)
        if not match:
            continue

        index = int(match.group(1))
        if index not in target_indices:
            continue

        first_value = match.group(2).split(",", 1)[0].strip()
        try:
            value = float(first_value)
        except ValueError:
            continue

        total += value
        n_read += 1
        if len(debug_info["sample_lines"]) < 5:
            debug_info["sample_lines"].append(stripped[:120])

    debug_info["n_values_read"] = n_read
    debug_info["sum"] = total
    return total, debug_info


def _parse_meters_from_csv(output_dir: Path) -> dict[str, float]:
    """Read run-period meter totals from ReadVarsESO CSV output."""
    totals: dict[str, float] = {}
    for csv_name in ("eplusmtr.csv", "eplusout.mtr.csv"):
        csv_path = output_dir / csv_name
        if not csv_path.is_file():
            continue

        df = pd.read_csv(csv_path)
        for meter in SITE_ENERGY_METERS:
            column = next(
                (
                    col
                    for col in df.columns
                    if meter.lower() in col.lower() and "runperiod" in col.lower()
                ),
                None,
            )
            if column is None:
                continue
            values = pd.to_numeric(df[column], errors="coerce").dropna()
            if not values.empty:
                totals[meter] = float(values.iloc[-1])
        if totals:
            return totals
    return totals


def _parse_ashrae55_hours(output_dir: Path, *, debug: bool = False) -> tuple[float, dict]:
    """Read ASHRAE 55 uncomfortable hours from eplustbl.csv (or .htm fallback)."""
    debug_info: dict = {"source": None, "raw_line": None, "value": None}

    csv_path = output_dir / "eplustbl.csv"
    if csv_path.is_file():
        for line in csv_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if ASHRAE55_LABEL in line:
                # Typical: ,Time Not Comfortable Based on Simple ASHRAE 55-2004,8395.50
                parts = [p.strip() for p in line.split(",")]
                for part in reversed(parts):
                    if not part:
                        continue
                    try:
                        value = float(part)
                        debug_info.update(
                            source=str(csv_path), raw_line=line.strip(), value=value
                        )
                        return value, debug_info
                    except ValueError:
                        continue

    htm_path = output_dir / "eplustbl.htm"
    if htm_path.is_file():
        text = htm_path.read_text(encoding="utf-8", errors="replace")
        match = re.search(
            re.escape(ASHRAE55_LABEL)
            + r".*?<td[^>]*>\s*([-+]?\d*\.?\d+)\s*</td>",
            text,
            re.DOTALL | re.IGNORECASE,
        )
        if match:
            value = float(match.group(1))
            debug_info.update(source=str(htm_path), raw_line=match.group(0)[:200], value=value)
            return value, debug_info

    raise ValueError(
        f"Could not find '{ASHRAE55_LABEL}' in {csv_path} or {htm_path}"
    )


def extract_metrics(output_dir: str | Path, *, debug: bool = False) -> dict[str, float]:
    """Extract prototype objective metrics from an EnergyPlus output directory.

    Objectives:
    - site_energy: Electricity:Facility + NATURALGAS:Facility (Joules, run period)
    - ashrae55_uncomfortable_hours: Simple ASHRAE 55-2004 uncomfortable hours
      from eplustbl.csv (PLACEHOLDER second objective for the prototype).

    Note: Zone Cooling Setpoint Not Met While Occupied Time is genuinely 0.0 in
    these models (confirmed in ESO + eplustbl). Do not use it as objective 2.
    """
    out_dir = Path(output_dir)
    mtr_path = out_dir / "eplusout.mtr"
    eso_path = out_dir / "eplusout.eso"

    meter_totals = _parse_meters_from_csv(out_dir)
    if not meter_totals:
        for meter in SITE_ENERGY_METERS:
            value, _ = _parse_runperiod_values(mtr_path, meter)
            if value > 0:
                meter_totals[meter] = value

    if not meter_totals:
        raise ValueError(f"Could not parse site energy meters from {out_dir}")

    site_energy = sum(meter_totals.values())
    ashrae55, ashrae_debug = _parse_ashrae55_hours(out_dir, debug=debug)

    if debug:
        setpoint_sum, setpoint_debug = _parse_runperiod_values(
            eso_path, SETPOINT_NOT_MET_VARIABLE, debug=True
        )
        print("--- debug: setpoint-not-met (NOT used as objective) ---")
        print(f"  indices found: {setpoint_debug.get('n_indices', 0)}")
        print(f"  sample headers: {setpoint_debug.get('sample_headers', [])}")
        print(f"  values read:    {setpoint_debug.get('n_values_read', 0)}")
        print(f"  sample lines:   {setpoint_debug.get('sample_lines', [])}")
        print(f"  sum (hours):    {setpoint_sum}")
        print("--- debug: ASHRAE 55 (used as objective 2) ---")
        print(f"  source:   {ashrae_debug.get('source')}")
        print(f"  raw line: {ashrae_debug.get('raw_line')}")
        print(f"  value:    {ashrae_debug.get('value')}")

    metrics = {
        "site_energy": float(site_energy),
        "ashrae55_uncomfortable_hours": float(ashrae55),
        # Alias kept so older optimize.py call sites still work during transition.
        "discomfort_proxy": float(ashrae55),
    }

    for key, value in metrics.items():
        if not math.isfinite(value):
            raise ValueError(f"Metric '{key}' is not finite: {value}")

    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Parse EnergyPlus metrics (Piece 3)")
    parser.add_argument(
        "--output-dir",
        default=None,
        help="EnergyPlus output directory containing eplusout.* / eplustbl.*",
    )
    parser.add_argument(
        "--all-trials",
        action="store_true",
        help="Re-parse trials/trial_00 .. trial_07 (no EnergyPlus re-run)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Print raw variable sources for discomfort debugging",
    )
    args = parser.parse_args()

    if args.all_trials:
        trials_root = PROJECT_ROOT / "trials"
        print(f"{'trial':<12} {'site_energy_J':>18} {'site_kwh':>12} {'ashrae55_h':>12}")
        for index in range(8):
            out_dir = trials_root / f"trial_{index:02d}" / "output"
            if not out_dir.is_dir():
                print(f"trial_{index:02d}     MISSING {out_dir}")
                continue
            metrics = extract_metrics(out_dir, debug=args.debug and index == 0)
            kwh = metrics["site_energy"] / 3_600_000.0
            print(
                f"trial_{index:02d}     "
                f"{metrics['site_energy']:18.2f} "
                f"{kwh:12.1f} "
                f"{metrics['ashrae55_uncomfortable_hours']:12.2f}"
            )
        return

    output_dir = Path(args.output_dir) if args.output_dir else PROJECT_ROOT / "baseline_run"
    metrics = extract_metrics(output_dir, debug=args.debug)
    kwh = metrics["site_energy"] / 3_600_000.0
    print(f"[parse_results] site_energy_J={metrics['site_energy']:.4f}")
    print(f"[parse_results] site_energy_kwh={kwh:.2f}")
    print(
        f"[parse_results] ashrae55_uncomfortable_hours="
        f"{metrics['ashrae55_uncomfortable_hours']:.4f}"
    )
    try:
        from progress_log import format_energy_report

        print(format_energy_report(extract_energy_report(output_dir)))
    except (FileNotFoundError, ValueError) as exc:
        print(f"[parse_results] energy report unavailable: {exc}")


if __name__ == "__main__":
    main()
