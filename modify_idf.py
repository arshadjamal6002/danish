"""Parametric IDF editor for the optimization pipeline."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from eppy.modeleditor import IDF

from config import BASE_IDF, IDD_FILE, PROJECT_ROOT, resolve_energyplus_home

# --- IDF object names (from Type II Quarter.idf) ---
COOLING_SCHEDULE_NAME = "Cooling set point schedule"
GLAZING_MATERIAL_NAME = "3"
WALL_INSULATION_MATERIAL = "Copy of AAC Block_.0354"
ROOF_SCREED_MATERIAL = "Floor/Roof Screed_.1895"

# Baseline nominal U-values used to map target U → layer thickness (prototype approximation).
BASELINE_WALL_U = 0.45
BASELINE_WALL_INSULATION_THICKNESS_M = 0.0354

BASELINE_ROOF_U = 0.22
BASELINE_ROOF_SCREED_THICKNESS_M = 0.1895

# Glazing U targets (W/m²K) → thickness/conductivity presets (simple glazing / IGU proxy).
GLAZING_U_PRESETS: dict[float, dict[str, float]] = {
    3.0: {"thickness": 0.006, "conductivity": 0.9},
    2.0: {"thickness": 0.012, "conductivity": 0.04},
    1.5: {"thickness": 0.016, "conductivity": 0.04},
}

# Thickness clamps (m) to keep IDF physically plausible.
MIN_AAC_THICKNESS_M = 0.015
MAX_AAC_THICKNESS_M = 0.25
MIN_SCREED_THICKNESS_M = 0.05
MAX_SCREED_THICKNESS_M = 0.45

TEST_PARAM_SETS = [
    {
        "cooling_setpoint_c": 24.0,
        "shgc": 0.45,
        "wall_u_value": 0.45,
        "roof_u_value": 0.22,
        "glazing_u_value": 2.66,
        "lpd": 5.0,
        "cop": 3.5,
    },
    {
        "cooling_setpoint_c": 25.0,
        "shgc": 0.40,
        "wall_u_value": 0.50,
        "roof_u_value": 0.24,
        "glazing_u_value": 2.0,
        "lpd": 4.0,
        "cop": 3.8,
    },
    {
        "cooling_setpoint_c": 24.0,
        "shgc": 0.35,
        "wall_u_value": 0.30,
        "roof_u_value": 0.14,
        "glazing_u_value": 1.5,
        "lpd": 3.0,
        "cop": 3.8,
    },
]


def _ensure_idd_loaded() -> None:
    resolve_energyplus_home()
    if not IDF.iddname or not Path(IDF.iddname).is_file():
        IDF.setiddname(str(IDD_FILE))


def load_base_idf(base_idf_path: str | Path | None = None) -> IDF:
    """Load the base IDF using the EnergyPlus IDD."""
    _ensure_idd_loaded()
    path = Path(base_idf_path) if base_idf_path else BASE_IDF
    return IDF(str(path))


def _set_cooling_setpoint(schedule, setpoint_c: float) -> None:
    """Update the global cooling setpoint schedule value."""
    target = str(setpoint_c)
    updated = False
    for field_name in schedule.fieldnames:
        if not field_name.startswith("Field_"):
            continue
        value = getattr(schedule, field_name)
        if value == "":
            continue
        if value.strip().replace(".", "", 1).isdigit():
            setattr(schedule, field_name, target)
            updated = True
            break
    if not updated:
        raise ValueError(
            f"Could not locate setpoint value in Schedule:Compact '{COOLING_SCHEDULE_NAME}'"
        )


def _thickness_for_target_u(
    target_u: float,
    baseline_u: float,
    baseline_thickness_m: float,
    min_m: float,
    max_m: float,
) -> float:
    """Scale insulation thickness inversely with target U (lower U → thicker layer)."""
    if target_u <= 0 or baseline_u <= 0:
        raise ValueError(f"U-values must be positive (got target={target_u}, baseline={baseline_u})")
    thickness = baseline_thickness_m * (baseline_u / target_u)
    return max(min_m, min(max_m, thickness))


def _apply_wall_u(idf: IDF, wall_u: float) -> None:
    material = idf.getobject("Material", WALL_INSULATION_MATERIAL)
    if material is None:
        raise ValueError(f"Missing Material '{WALL_INSULATION_MATERIAL}'")
    thickness = _thickness_for_target_u(
        wall_u,
        BASELINE_WALL_U,
        BASELINE_WALL_INSULATION_THICKNESS_M,
        MIN_AAC_THICKNESS_M,
        MAX_AAC_THICKNESS_M,
    )
    material.Thickness = thickness


def _apply_roof_u(idf: IDF, roof_u: float) -> None:
    material = idf.getobject("Material", ROOF_SCREED_MATERIAL)
    if material is None:
        raise ValueError(f"Missing Material '{ROOF_SCREED_MATERIAL}'")
    thickness = _thickness_for_target_u(
        roof_u,
        BASELINE_ROOF_U,
        BASELINE_ROOF_SCREED_THICKNESS_M,
        MIN_SCREED_THICKNESS_M,
        MAX_SCREED_THICKNESS_M,
    )
    material.Thickness = thickness


def _apply_glazing(idf: IDF, shgc: float, glazing_u: float) -> None:
    glazing = idf.getobject("WindowMaterial:Glazing", GLAZING_MATERIAL_NAME)
    if glazing is None:
        raise ValueError(f"Missing WindowMaterial:Glazing '{GLAZING_MATERIAL_NAME}'")

    glazing.Solar_Transmittance_at_Normal_Incidence = float(shgc)

    preset = GLAZING_U_PRESETS.get(round(glazing_u, 1))
    if preset is None:
        # Interpolate thickness from baseline U=2.66, 6 mm single pane.
        baseline_u = 2.66
        thickness = 0.006 * (baseline_u / glazing_u)
        thickness = max(0.003, min(0.024, thickness))
        glazing.Thickness = thickness
        glazing.Conductivity = 0.9 if glazing_u >= 2.5 else 0.04
    else:
        glazing.Thickness = preset["thickness"]
        glazing.Conductivity = preset["conductivity"]


def _apply_lpd(idf: IDF, lpd: float) -> None:
    for light in idf.idfobjects.get("Lights", []):
        if hasattr(light, "Watts_per_Zone_Floor_Area"):
            light.Watts_per_Zone_Floor_Area = float(lpd)
        elif hasattr(light, "Watts_per_Zone_Area"):
            light.Watts_per_Zone_Area = float(lpd)


def _apply_cop(idf: IDF, cop: float) -> None:
    for coil in idf.idfobjects.get("Coil:Cooling:DX:SingleSpeed", []):
        if hasattr(coil, "Gross_Rated_Cooling_COP"):
            coil.Gross_Rated_Cooling_COP = float(cop)
    for coil in idf.idfobjects.get("Coil:Heating:DX:SingleSpeed", []):
        if hasattr(coil, "Gross_Rated_Heating_COP"):
            coil.Gross_Rated_Heating_COP = float(cop)


def apply_params(idf: IDF, params: dict) -> IDF:
    """Apply design parameters to the IDF (edited in place).

    Supported keys (see params.yaml):
    - cooling_setpoint_c
    - shgc  (also accepts glazing_solar_transmittance)
    - wall_u_value
    - roof_u_value
    - glazing_u_value
    - lpd
    - cop
    """
    if "cooling_setpoint_c" in params:
        schedule = idf.getobject("Schedule:Compact", COOLING_SCHEDULE_NAME)
        if schedule is None:
            raise ValueError(f"Missing Schedule:Compact '{COOLING_SCHEDULE_NAME}'")
        _set_cooling_setpoint(schedule, float(params["cooling_setpoint_c"]))

    shgc = params.get("shgc", params.get("glazing_solar_transmittance"))
    glazing_u = params.get("glazing_u_value")
    if shgc is not None and glazing_u is not None:
        _apply_glazing(idf, float(shgc), float(glazing_u))
    elif shgc is not None:
        glazing = idf.getobject("WindowMaterial:Glazing", GLAZING_MATERIAL_NAME)
        if glazing is None:
            raise ValueError(f"Missing WindowMaterial:Glazing '{GLAZING_MATERIAL_NAME}'")
        glazing.Solar_Transmittance_at_Normal_Incidence = float(shgc)
    elif glazing_u is not None:
        glazing = idf.getobject("WindowMaterial:Glazing", GLAZING_MATERIAL_NAME)
        if glazing is None:
            raise ValueError(f"Missing WindowMaterial:Glazing '{GLAZING_MATERIAL_NAME}'")
        current_shgc = float(glazing.Solar_Transmittance_at_Normal_Incidence)
        _apply_glazing(idf, current_shgc, float(glazing_u))

    if "wall_u_value" in params:
        _apply_wall_u(idf, float(params["wall_u_value"]))

    if "roof_u_value" in params:
        _apply_roof_u(idf, float(params["roof_u_value"]))

    if "lpd" in params:
        _apply_lpd(idf, float(params["lpd"]))

    if "cop" in params:
        _apply_cop(idf, float(params["cop"]))

    return idf


def save_trial_idf(
    base_idf_path: str | Path,
    params: dict,
    trial_dir: str | Path,
    filename: str = "model.idf",
) -> Path:
    """Create a trial folder and save a parameterized IDF."""
    trial_path = Path(trial_dir)
    trial_path.mkdir(parents=True, exist_ok=True)
    idf = load_base_idf(base_idf_path)
    edited = apply_params(idf, params)
    out_path = trial_path / filename
    edited.saveas(str(out_path))
    return out_path


def run_piece1_test(base_idf_path: str | Path | None = None) -> list[Path]:
    """Generate three hardcoded trial IDFs for validation."""
    base = base_idf_path or BASE_IDF
    outputs: list[Path] = []
    for index, params in enumerate(TEST_PARAM_SETS, start=1):
        trial_dir = PROJECT_ROOT / "trials" / f"test_{index:02d}"
        out_path = save_trial_idf(base, params, trial_dir)
        outputs.append(out_path)
        print(f"[Piece 1] Wrote {out_path} with params={params}")
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description="Parametric IDF editor (Piece 1)")
    parser.add_argument(
        "--base",
        default=str(BASE_IDF),
        help="Path to base IDF (default: Type II Quarter.idf)",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Run Piece 1 test: write 3 hardcoded trial IDFs",
    )
    args = parser.parse_args()

    if args.test:
        run_piece1_test(args.base)
        return

    parser.error("No action specified. Use --test to generate validation IDFs.")


if __name__ == "__main__":
    main()
