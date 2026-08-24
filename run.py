"""Client-friendly Building Energy Optimizer.

Double-click "Run Optimization.bat", or:
  python run.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from config import (
    BASE_IDF,
    PROJECT_ROOT,
    idf_supports_parametric_edits,
    list_project_idfs,
    resolve_energyplus_home,
)
from optimize import run_optimization
from param_config import load_param_config, parameter_names, recommended_trials, study_name_from_config
from progress_log import ProgressLogger
from refine import (
    find_trial_by_number,
    format_trial_summary,
    load_completed_trials,
    pareto_trials,
    prompt_refine_config,
    refine_results_path,
    save_param_config,
    trials_root_for_config,
)

WEATHER_DIR = PROJECT_ROOT / "weather"
RESULTS_DIR = PROJECT_ROOT / "results"


def _list_idf_files() -> list[Path]:
    return list_project_idfs()


def _choose_idf(log: ProgressLogger) -> Path:
    files = _list_idf_files()
    if not files:
        log.info("No model (.idf) files found in the project folder.")
        log.info(f"Please put an .idf file in: {PROJECT_ROOT}")
        raise SystemExit(1)

    default_index = next(
        (i for i, path in enumerate(files) if path.name == BASE_IDF.name),
        0,
    )

    log.info("Available model files:")
    for index, path in enumerate(files, start=1):
        tag = " (recommended)" if idf_supports_parametric_edits(path) else " (param edits not configured)"
        log.info(f"  {index}. {path.name}{tag}")

    while True:
        raw = _prompt("Choose model file number", str(default_index + 1))
        try:
            choice = int(raw)
            if 1 <= choice <= len(files):
                selected = files[choice - 1]
                log.info(f"Using model: {selected.name}")
                if not idf_supports_parametric_edits(selected):
                    log.info(
                        "  Note: modify_idf.py is only wired for Type II Quarter.idf. "
                        "Other models will run but design parameters may not apply correctly."
                    )
                return selected
        except ValueError:
            pass
        log.info("Please enter a valid number from the list.")


def _list_weather_files() -> list[Path]:
    if not WEATHER_DIR.is_dir():
        return []
    return sorted(WEATHER_DIR.glob("*.epw"))


def _prompt(message: str, default: str | None = None) -> str:
    if default is None:
        return input(message).strip()
    answer = input(f"{message} [{default}]: ").strip()
    return answer if answer else default


def _choose_weather(log: ProgressLogger) -> Path:
    files = _list_weather_files()
    if not files:
        log.info("No weather (.epw) files found in the weather folder.")
        log.info(f"Please put an .epw file in: {WEATHER_DIR}")
        raise SystemExit(1)

    if len(files) == 1:
        log.info(f"Weather file: {files[0].name}")
        return files[0]

    log.info("Available weather files:")
    for index, path in enumerate(files, start=1):
        log.info(f"  {index}. {path.name}")

    while True:
        raw = _prompt("Choose weather file number", "1")
        try:
            choice = int(raw)
            if 1 <= choice <= len(files):
                selected = files[choice - 1]
                log.info(f"Using: {selected.name}")
                return selected
        except ValueError:
            pass
        log.info("Please enter a valid number from the list.")


def _choose_trials(log: ProgressLogger, default: int) -> int:
    while True:
        raw = _prompt("How many design trials to run?", str(default))
        try:
            value = int(raw)
            if value >= 1:
                return value
        except ValueError:
            pass
        log.info("Please enter a whole number (e.g. 8).")


def _choose_fresh(log: ProgressLogger, *, default_yes: bool = False) -> bool:
    db = PROJECT_ROOT / "prototype_study.db"
    if not db.is_file():
        return True
    default = "N" if default_yes else "Y"
    answer = _prompt("Continue previous run? (Y = continue, N = start fresh)", default)
    return answer.lower().startswith("n")


def _choose_mode(log: ProgressLogger) -> str:
    log.info("Mode:")
    log.info("  1. New / continue broad search")
    log.info("  2. Refine around a previous trial")
    while True:
        raw = _prompt("Choose mode", "1")
        if raw in {"1", "2"}:
            return "broad" if raw == "1" else "refine"
        log.info("Please enter 1 or 2.")


def _choose_refine_method(log: ProgressLogger) -> str:
    log.info("")
    log.info("How should refine values be chosen?")
    log.info("  1. Auto neighborhood (around seed +/- one step)")
    log.info("  2. I will type discrete values myself")
    while True:
        raw = _prompt("Choose refine method", "1")
        if raw in {"1", "2"}:
            return "auto" if raw == "1" else "manual"
        log.info("Please enter 1 or 2.")


def _choose_seed_trial(log: ProgressLogger, base_config: dict) -> dict:
    parent_study = study_name_from_config(base_config)
    rows = load_completed_trials(parent_study)
    if not rows:
        log.info("No completed trials found.")
        log.info("Run a broad search first (mode 1), then refine.")
        raise SystemExit(1)

    log.info(f"Previous study: {parent_study} ({len(rows)} completed trials)")
    log.blank()
    log.info("Best trade-offs so far:")
    pareto = pareto_trials(rows)
    if pareto:
        for row in pareto[:10]:
            log.info(f"  {format_trial_summary(row, base_config)}")
    else:
        log.info("  (no Pareto set found — showing latest trials)")
        for row in rows[-5:]:
            log.info(f"  {format_trial_summary(row, base_config)}")

    log.blank()
    while True:
        raw = _prompt("Refine around which trial number?")
        try:
            trial_number = int(raw)
            seed = find_trial_by_number(rows, trial_number)
            if seed is not None:
                log.info(f"Seed: {format_trial_summary(seed, base_config)}")
                return seed
        except ValueError:
            pass
        log.info("Please enter a valid trial number from the list above.")


def _run_refine_flow(
    log: ProgressLogger,
    base_config: dict,
    base_idf: Path,
    epw: Path,
) -> None:
    seed_trial = _choose_seed_trial(log, base_config)
    method = _choose_refine_method(log)

    while True:
        raw = _prompt("How many refine trials to run?", "10")
        try:
            n_trials = int(raw)
            if n_trials >= 1:
                break
        except ValueError:
            pass
        log.info("Please enter a whole number (e.g. 10).")

    refine_config = prompt_refine_config(
        base_config,
        seed_trial,
        prompt_fn=_prompt,
        log_info=log.info,
        n_trials=n_trials,
        mode=method,
    )
    saved_path = save_param_config(refine_config, refine_results_path(refine_config))
    log.info(f"Saved refine settings: {saved_path}")

    log.blank()
    fresh = _choose_fresh(log, default_yes=True)
    trials_root = trials_root_for_config(refine_config)

    log.blank()
    log.info("Starting refine optimization...")
    log.info("(You can close this window later with Ctrl+C — progress is saved.)")
    log.blank()

    run_optimization(
        base_idf,
        epw,
        n_trials,
        RESULTS_DIR,
        trials_root=trials_root,
        log=log,
        fresh=fresh,
        config=refine_config,
        refine_context=refine_config.get("refine"),
    )


def main() -> None:
    os.environ.setdefault("ENERGYPLUS_HOME", "F:/")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = RESULTS_DIR / "run_log.txt"

    with ProgressLogger(log_path) as log:
        log.banner("Building Energy Optimizer")
        log.timestamp()
        log.blank()

        try:
            home = resolve_energyplus_home()
            log.info(f"EnergyPlus found: {home}")
        except FileNotFoundError as exc:
            log.info(str(exc))
            log.info("Install EnergyPlus 9.4.0 or set ENERGYPLUS_HOME, then try again.")
            input("\nPress Enter to close...")
            raise SystemExit(1)

        try:
            param_config = load_param_config()
        except FileNotFoundError:
            param_config = None

        log.blank()

        try:
            base_idf = _choose_idf(log)
            log.blank()
            epw = _choose_weather(log)
            log.blank()
            mode = _choose_mode(log)
            log.blank()

            if mode == "refine":
                if not param_config:
                    log.info("params.yaml is required for refine mode.")
                    raise SystemExit(1)
            else:
                if param_config:
                    log.info(f"Parameters ({len(parameter_names(param_config))}): "
                             f"{', '.join(parameter_names(param_config))}")
                    log.info("Edit params.yaml to change design bounds.")
                else:
                    log.info("params.yaml not found — using built-in defaults.")
                log.blank()
                default_trials = recommended_trials(param_config) if param_config else 50
                n_trials = _choose_trials(log, default_trials)
                fresh = _choose_fresh(log)
        except (EOFError, KeyboardInterrupt):
            log.blank()
            log.info("Cancelled.")
            raise SystemExit(130)

        try:
            if mode == "refine":
                _run_refine_flow(log, param_config, base_idf, epw)
            else:
                log.blank()
                log.info("Starting optimization...")
                log.info("(You can close this window later with Ctrl+C — progress is saved.)")
                log.blank()
                run_optimization(
                    base_idf,
                    epw,
                    n_trials,
                    RESULTS_DIR,
                    log=log,
                    fresh=fresh,
                    config=param_config,
                )
        except SystemExit as exc:
            if exc.code == 130:
                input("\nPress Enter to close...")
            raise
        except Exception as exc:
            log.blank()
            log.info(f"Something went wrong: {exc}")
            log.info("Send results\\run_log.txt to your engineer if you need help.")
            input("\nPress Enter to close...")
            raise SystemExit(1)

        log.blank()
        log.info("You can open the results folder now.")
        input("\nPress Enter to close...")


if __name__ == "__main__":
    # Ensure project folder is on path when launched from the .bat
    sys.path.insert(0, str(PROJECT_ROOT))
    main()
