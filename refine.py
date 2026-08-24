"""Refine-around-a-trial workflow (coarse -> local search -> final polish)."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Callable

import optuna
import yaml

from config import PROJECT_ROOT
from param_config import (
    format_params_short,
    load_param_config,
    parameter_names,
    recommended_trials,
    study_name_from_config,
)

STORAGE_URL = "sqlite:///prototype_study.db"
RESULTS_DIR = PROJECT_ROOT / "results"
ALL_TRIALS_CSV = RESULTS_DIR / "all_trials.csv"


def _coerce_value(raw: str) -> int | float:
    text = raw.strip()
    if not text:
        raise ValueError("empty value")
    if "." in text:
        return float(text)
    try:
        return int(text)
    except ValueError:
        return float(text)


def _normalize_choices(values: list[Any]) -> list[Any]:
    seen: list[Any] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def _choices_for_param(base_config: dict[str, Any], name: str) -> list[Any]:
    spec = base_config["parameters"][name]
    if "choices" in spec:
        return list(spec["choices"])
    ptype = spec.get("type", "float")
    low = spec["min"]
    high = spec["max"]
    if ptype == "float" and float(low) == float(high):
        return [float(low)]
    if ptype == "int" and int(low) == int(high):
        return [int(low)]
    return []


def _nearest_index(choices: list[Any], seed: Any) -> int:
    if seed in choices:
        return choices.index(seed)
    numeric_seed = float(seed)
    return min(range(len(choices)), key=lambda i: abs(float(choices[i]) - numeric_seed))


def auto_neighborhood_choices(
    base_config: dict[str, Any], name: str, seed: Any
) -> list[Any]:
    """Return seed +/- one step in the base categorical list, or lock if fixed."""
    choices = _choices_for_param(base_config, name)
    if not choices:
        return [seed]
    if len(choices) == 1:
        return choices

    index = _nearest_index(choices, seed)
    start = max(0, index - 1)
    end = min(len(choices) - 1, index + 1)
    return _normalize_choices(choices[start : end + 1])


def build_auto_refine_config(
    base_config: dict[str, Any],
    seed_trial: dict[str, Any],
    *,
    n_trials: int = 10,
) -> dict[str, Any]:
    """Build a refine params config by locking or +/- one step around the seed."""
    parent_number = int(seed_trial["trial_number"])
    parameters: dict[str, Any] = {}

    for name in parameter_names(base_config):
        seed_value = seed_trial.get(name)
        if seed_value is None or seed_value == "":
            continue
        neighborhood = auto_neighborhood_choices(base_config, name, seed_value)
        parameters[name] = {"type": "categorical", "choices": neighborhood}

    return {
        "study_name": f"{study_name_from_config(base_config)}_refine_t{parent_number}",
        "recommended_trials": n_trials,
        "refine": {
            "parent_study": study_name_from_config(base_config),
            "parent_trial_number": parent_number,
            "parent_params": {
                name: seed_trial[name]
                for name in parameter_names(base_config)
                if seed_trial.get(name) not in (None, "")
            },
            "parent_site_energy_kwh": seed_trial.get("site_energy_kwh"),
            "parent_ashrae55_uncomfortable_hours": seed_trial.get(
                "ashrae55_uncomfortable_hours"
            ),
        },
        "parameters": parameters,
    }


def build_manual_refine_config(
    base_config: dict[str, Any],
    seed_trial: dict[str, Any],
    manual_choices: dict[str, list[Any]],
    *,
    n_trials: int = 10,
) -> dict[str, Any]:
    parent_number = int(seed_trial["trial_number"])
    parameters: dict[str, Any] = {}

    for name in parameter_names(base_config):
        seed_value = seed_trial.get(name)
        if seed_value is None or seed_value == "":
            continue
        choices = manual_choices.get(name)
        if not choices:
            choices = [seed_value]
        parameters[name] = {"type": "categorical", "choices": _normalize_choices(choices)}

    return {
        "study_name": f"{study_name_from_config(base_config)}_refine_t{parent_number}",
        "recommended_trials": n_trials,
        "refine": {
            "parent_study": study_name_from_config(base_config),
            "parent_trial_number": parent_number,
            "parent_params": {
                name: seed_trial[name]
                for name in parameter_names(base_config)
                if seed_trial.get(name) not in (None, "")
            },
            "parent_site_energy_kwh": seed_trial.get("site_energy_kwh"),
            "parent_ashrae55_uncomfortable_hours": seed_trial.get(
                "ashrae55_uncomfortable_hours"
            ),
        },
        "parameters": parameters,
    }


def save_param_config(config: dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(config, handle, sort_keys=False, default_flow_style=False)
    return path


def load_completed_trials_csv(path: Path | None = None) -> list[dict[str, Any]]:
    csv_path = path or ALL_TRIALS_CSV
    if not csv_path.is_file():
        return []

    rows: list[dict[str, Any]] = []
    with csv_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if row.get("status") and row["status"] != "COMPLETE":
                continue
            parsed: dict[str, Any] = dict(row)
            if parsed.get("trial_number"):
                parsed["trial_number"] = int(parsed["trial_number"])
            for key in ("site_energy_kwh", "ashrae55_uncomfortable_hours"):
                if parsed.get(key) not in (None, ""):
                    parsed[key] = float(parsed[key])
            for name in (
                "cooling_setpoint_c",
                "shgc",
                "wall_u_value",
                "roof_u_value",
                "glazing_u_value",
                "lpd",
                "cop",
            ):
                if parsed.get(name) not in (None, ""):
                    parsed[name] = _coerce_value(str(parsed[name]))
            rows.append(parsed)
    return rows


def load_completed_trials_from_study(study_name: str) -> list[dict[str, Any]]:
    if not (PROJECT_ROOT / "prototype_study.db").is_file():
        return []

    try:
        study = optuna.load_study(study_name=study_name, storage=STORAGE_URL)
    except KeyError:
        return []

    base_config = load_param_config()
    rows: list[dict[str, Any]] = []
    for trial in study.trials:
        if trial.state != optuna.trial.TrialState.COMPLETE or not trial.values:
            continue
        row: dict[str, Any] = {
            "trial_number": trial.number + 1,
            "site_energy_kwh": trial.values[0] / 3_600_000.0,
            "ashrae55_uncomfortable_hours": trial.values[1],
            "status": trial.state.name,
        }
        row.update(trial.params)
        rows.append(row)
    rows.sort(key=lambda item: item["trial_number"])
    return rows


def load_completed_trials(parent_study: str | None = None) -> list[dict[str, Any]]:
    parent_study = parent_study or study_name_from_config()
    rows = load_completed_trials_csv()
    if rows:
        return rows
    return load_completed_trials_from_study(parent_study)


def pareto_trials(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return non-dominated trials (minimize energy and ASHRAE 55 hours)."""
    if not rows:
        return []

    candidates = [
        row
        for row in rows
        if row.get("site_energy_kwh") is not None
        and row.get("ashrae55_uncomfortable_hours") is not None
    ]
    pareto: list[dict[str, Any]] = []
    for row in candidates:
        dominated = False
        for other in candidates:
            if other is row:
                continue
            if (
                other["site_energy_kwh"] <= row["site_energy_kwh"]
                and other["ashrae55_uncomfortable_hours"]
                <= row["ashrae55_uncomfortable_hours"]
                and (
                    other["site_energy_kwh"] < row["site_energy_kwh"]
                    or other["ashrae55_uncomfortable_hours"]
                    < row["ashrae55_uncomfortable_hours"]
                )
            ):
                dominated = True
                break
        if not dominated:
            pareto.append(row)
    pareto.sort(key=lambda row: (row["site_energy_kwh"], row["ashrae55_uncomfortable_hours"]))
    return pareto


def find_trial_by_number(rows: list[dict[str, Any]], trial_number: int) -> dict[str, Any] | None:
    for row in rows:
        if int(row["trial_number"]) == trial_number:
            return row
    return None


def format_trial_summary(row: dict[str, Any], base_config: dict[str, Any]) -> str:
    params = {
        name: row[name]
        for name in parameter_names(base_config)
        if row.get(name) not in (None, "")
    }
    return (
        f"Trial {row['trial_number']}: "
        f"{row.get('site_energy_kwh', 0):,.1f} kWh | "
        f"{row.get('ashrae55_uncomfortable_hours', 0):,.1f} ASHRAE h "
        f"({format_params_short(params)})"
    )


def format_refine_space(config: dict[str, Any]) -> str:
    lines = ["Confirm refine search space:"]
    for name, spec in config["parameters"].items():
        choices = spec.get("choices", [])
        lines.append(f"  {name}: {choices}")
    return "\n".join(lines)


def trials_root_for_config(config: dict[str, Any]) -> Path:
    study_name = study_name_from_config(config)
    suffix = study_name.split("_refine_")[-1] if "_refine_" in study_name else study_name
    return PROJECT_ROOT / "trials" / suffix


def refine_results_path(config: dict[str, Any]) -> Path:
    parent = config.get("refine", {}).get("parent_trial_number", "x")
    return RESULTS_DIR / f"refine_t{parent}_params.yaml"


def parse_manual_values(raw: str, seed: Any) -> list[Any]:
    text = raw.strip()
    if not text:
        return [seed]
    return [_coerce_value(part) for part in text.split(",") if part.strip()]


def prompt_refine_config(
    base_config: dict[str, Any],
    seed_trial: dict[str, Any],
    *,
    prompt_fn: Callable[[str, str | None], str],
    log_info: Callable[[str], None],
    n_trials: int,
    mode: str,
) -> dict[str, Any]:
    """Build refine config via auto neighborhood or client-typed discrete values."""
    if mode == "auto":
        config = build_auto_refine_config(base_config, seed_trial, n_trials=n_trials)
        log_info("")
        log_info("Auto neighborhood (discrete):")
        for name, spec in config["parameters"].items():
            log_info(f"  {name}: {spec['choices']}")
        return config

    manual_choices: dict[str, list[Any]] = {}
    log_info("")
    log_info("Enter comma-separated values to TRY, or press Enter to LOCK at seed.")
    for name in parameter_names(base_config):
        seed_value = seed_trial.get(name)
        if seed_value is None or seed_value == "":
            continue
        raw = prompt_fn(
            f"{name} [seed={seed_value}] values or Enter to lock",
            None,
        )
        choices = parse_manual_values(raw, seed_value)
        manual_choices[name] = choices
        tag = "locked" if len(choices) == 1 else "try"
        log_info(f"  -> {choices}  ({tag})")

    config = build_manual_refine_config(
        base_config, seed_trial, manual_choices, n_trials=n_trials
    )
    log_info("")
    log_info(format_refine_space(config))
    confirm = prompt_fn("OK? (Y/N)", "Y")
    if confirm.lower().startswith("n"):
        raise SystemExit("Refine cancelled.")
    return config
