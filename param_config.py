"""Load design parameter bounds from params.yaml and suggest Optuna values."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import optuna
import yaml

from config import PROJECT_ROOT

DEFAULT_PARAMS_FILE = PROJECT_ROOT / "params.yaml"


def load_param_config(path: Path | None = None) -> dict[str, Any]:
    """Load parameter configuration from YAML."""
    config_path = path or DEFAULT_PARAMS_FILE
    if not config_path.is_file():
        raise FileNotFoundError(f"Parameter config not found: {config_path}")
    with config_path.open(encoding="utf-8") as handle:
        config = yaml.safe_load(handle)
    if not config or "parameters" not in config:
        raise ValueError(f"Invalid parameter config (missing 'parameters'): {config_path}")
    return config


def parameter_names(config: dict[str, Any] | None = None) -> list[str]:
    config = config or load_param_config()
    return list(config["parameters"].keys())


def study_name_from_config(config: dict[str, Any] | None = None) -> str:
    config = config or load_param_config()
    return str(config.get("study_name", "type_ii_quarter_prototype"))


def recommended_trials(config: dict[str, Any] | None = None) -> int:
    config = config or load_param_config()
    return int(config.get("recommended_trials", 50))


def suggest_design_params(trial: optuna.Trial, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Suggest one parameter set for an Optuna trial from params.yaml."""
    config = config or load_param_config()
    params: dict[str, Any] = {}

    for name, spec in config["parameters"].items():
        if "choices" in spec:
            params[name] = trial.suggest_categorical(name, spec["choices"])
            continue

        ptype = spec.get("type", "float")
        if ptype == "float":
            low = float(spec["min"])
            high = float(spec["max"])
            if low == high:
                params[name] = low
            else:
                params[name] = trial.suggest_float(name, low, high)
        elif ptype == "int":
            params[name] = trial.suggest_int(name, int(spec["min"]), int(spec["max"]))
        else:
            raise ValueError(f"Unsupported parameter type '{ptype}' for '{name}'")

    return params


def format_params_short(params: dict[str, Any]) -> str:
    """One-line summary for logging."""
    parts = []
    for key, value in params.items():
        if isinstance(value, float):
            parts.append(f"{key}={value:.3f}" if abs(value) < 10 else f"{key}={value:.1f}")
        else:
            parts.append(f"{key}={value}")
    return ", ".join(parts)
