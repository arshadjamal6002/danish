"""Optuna multi-objective optimization loop.

CLI example:
  python optimize.py --epw weather/file.epw --n-trials 50 --fresh

Client-friendly entry point: Run Optimization.bat / run.py
Parameter bounds: edit params.yaml (no code changes needed).
"""

from __future__ import annotations

import argparse
import csv
import signal
import sys
import time
from pathlib import Path

import optuna

from config import BASE_IDF, PROJECT_ROOT
from modify_idf import save_trial_idf
from param_config import (
    format_params_short,
    load_param_config,
    parameter_names,
    recommended_trials,
    study_name_from_config,
    suggest_design_params,
)
from parse_results import extract_energy_report, extract_metrics
from progress_log import (
    ProgressLogger,
    format_duration,
    format_energy_report,
    joules_to_kwh,
    set_client_quiet,
    tech_print,
)
from run_energyplus import run_scenario

STORAGE_URL = "sqlite:///prototype_study.db"


def _metric_fieldnames(config: dict) -> list[str]:
    return parameter_names(config) + ["site_energy_kwh", "ashrae55_uncomfortable_hours"]


def _trial_row(trial: optuna.Trial, config: dict) -> dict:
    site_energy_j = trial.values[0] if trial.values else None
    ashrae55 = trial.values[1] if trial.values else None
    row = {name: trial.params.get(name) for name in parameter_names(config)}
    row.update(
        {
            "trial_number": trial.number + 1,
            "site_energy_kwh": (
                round(joules_to_kwh(site_energy_j), 2) if site_energy_j is not None else None
            ),
            "ashrae55_uncomfortable_hours": (
                round(ashrae55, 2) if ashrae55 is not None else None
            ),
            "site_energy_j": site_energy_j,
            "status": trial.state.name,
        }
    )
    return row


def export_pareto_results(study: optuna.Study, out_dir: Path, config: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "pareto_results.csv"
    fieldnames = ["trial_number"] + _metric_fieldnames(config)

    rows = [_trial_row(trial, config) for trial in study.best_trials]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    tech_print(f"[optimize] Wrote {csv_path} ({len(rows)} Pareto trials)")
    return csv_path


def export_all_trials(study: optuna.Study, out_dir: Path, config: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "all_trials.csv"
    fieldnames = ["trial_number"] + _metric_fieldnames(config) + ["status"]

    rows = [
        _trial_row(trial, config)
        for trial in study.trials
        if trial.state == optuna.trial.TrialState.COMPLETE
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    tech_print(f"[optimize] Wrote {csv_path} ({len(rows)} trials)")
    return csv_path


def write_summary(
    study: optuna.Study,
    out_dir: Path,
    config: dict,
    *,
    base_idf: Path,
    epw_path: Path,
    total_seconds: float,
    log: ProgressLogger | None = None,
    refine_context: dict | None = None,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "summary.txt"
    completed = [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
    pareto = study.best_trials

    lines = [
        "Building Energy Optimizer — Run Summary",
        "=" * 44,
        f"Model: {base_idf.name}",
        f"Weather: {epw_path.name}",
        f"Study: {study_name_from_config(config)}",
        f"Parameters: {', '.join(parameter_names(config))}",
        f"Completed trials: {len(completed)}",
        f"Total time: {format_duration(total_seconds)}",
    ]
    if refine_context:
        parent = refine_context.get("parent_trial_number")
        lines.extend(
            [
                "",
                f"Refine parent: Trial {parent} "
                f"({refine_context.get('parent_study', 'unknown study')})",
                f"  Parent energy:  {refine_context.get('parent_site_energy_kwh'):,.1f} kWh",
                f"  Parent comfort: {refine_context.get('parent_ashrae55_uncomfortable_hours'):,.1f} ASHRAE h",
            ]
        )
    lines.extend(["", "Best trade-offs (Pareto front):"])
    if not pareto:
        lines.append("  (none yet)")
    else:
        for trial in pareto:
            row = _trial_row(trial, config)
            param_bits = ", ".join(
                f"{k}={row[k]}" for k in parameter_names(config) if row.get(k) is not None
            )
            lines.append(
                f"  Trial {row['trial_number']}: "
                f"{row['site_energy_kwh']:.1f} kWh, "
                f"{row['ashrae55_uncomfortable_hours']:.1f} ASHRAE 55 h "
                f"({param_bits})"
            )

    lines.extend(
        [
            "",
            "Files:",
            f"  {out_dir / 'pareto_results.csv'}",
            f"  {out_dir / 'all_trials.csv'}",
            f"  {out_dir / 'run_log.txt'}",
            "",
            "Edit params.yaml to change design parameter bounds.",
        ]
    )
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    if log:
        log.info(f"Summary saved to: {path}")
    return path


def build_objective(
    base_idf: Path,
    epw_path: Path,
    trials_root: Path,
    config: dict,
    *,
    log: ProgressLogger | None = None,
    target_total: int = 0,
    completed_before: int = 0,
    refine_context: dict | None = None,
):
    parent_energy = None
    parent_ashrae = None
    parent_trial_number = None
    if refine_context:
        parent_energy = refine_context.get("parent_site_energy_kwh")
        parent_ashrae = refine_context.get("parent_ashrae55_uncomfortable_hours")
        parent_trial_number = refine_context.get("parent_trial_number")

    def objective(trial: optuna.Trial) -> tuple[float, float]:
        of_total = target_total if target_total else trial.number + 1
        human_index = trial.number + 1

        params = suggest_design_params(trial, config)
        trial_dir = trials_root / f"trial_{trial.number:02d}"
        output_dir = trial_dir / "output"
        trial_start = time.perf_counter()

        if log:
            if parent_trial_number is not None:
                log.section(
                    f"Trial {human_index} of {of_total}  "
                    f"(refine around trial {parent_trial_number})"
                )
            else:
                log.section(f"Trial {human_index} of {of_total}")
            log.info(f"  Settings: {format_params_short(params)}")
            if parent_trial_number is not None and refine_context.get("parent_params"):
                log.info(
                    f"  Parent seed: trial {parent_trial_number} "
                    f"({format_params_short(refine_context['parent_params'])})"
                )
        else:
            tech_print(f"[optimize] Starting trial {trial.number} params={params}")

        try:
            t0 = time.perf_counter()
            idf_path = save_trial_idf(base_idf, params, trial_dir)
            edit_s = time.perf_counter() - t0
            if log:
                log.step("Adjusting design settings...", edit_s)

            t0 = time.perf_counter()
            ok = run_scenario(idf_path, epw_path, output_dir)
            sim_s = time.perf_counter() - t0
            if log:
                log.step("Running building simulation...", sim_s)
            if not ok:
                if log:
                    log.info("  Simulation failed — skipping this trial.")
                raise optuna.TrialPruned("EnergyPlus run failed")

            t0 = time.perf_counter()
            metrics = extract_metrics(output_dir)
            parse_s = time.perf_counter() - t0
            if log:
                log.step("Reading results...", parse_s)

            ashrae55 = metrics["ashrae55_uncomfortable_hours"]
            trial_s = time.perf_counter() - trial_start

            if log:
                try:
                    report = extract_energy_report(output_dir)
                    log.block(format_energy_report(report))
                except (FileNotFoundError, ValueError) as exc:
                    energy_kwh = joules_to_kwh(metrics["site_energy"])
                    log.info(f"  Energy use:      {energy_kwh:,.1f} kWh")
                    log.info(f"  (Could not format energy tables: {exc})")
                log.info(f"  ASHRAE 55 uncomfortable hours: {ashrae55:,.1f}")
                if parent_energy is not None and parent_ashrae is not None:
                    energy_kwh = joules_to_kwh(metrics["site_energy"])
                    energy_delta = (
                        (energy_kwh - parent_energy) / parent_energy * 100.0
                        if parent_energy
                        else 0.0
                    )
                    comfort_delta = ashrae55 - parent_ashrae
                    log.info(
                        f"  vs parent trial {parent_trial_number}: "
                        f"energy {energy_delta:+.1f}% | "
                        f"comfort {comfort_delta:+,.1f} h"
                    )
                log.step("Trial total:", trial_s)
            else:
                tech_print(
                    f"[optimize] Trial {trial.number}: "
                    f"site_energy={metrics['site_energy']:.4f}, "
                    f"ashrae55={ashrae55:.4f}, "
                    f"params={params}"
                )

            trial.set_user_attr("edit_seconds", round(edit_s, 2))
            trial.set_user_attr("sim_seconds", round(sim_s, 2))
            trial.set_user_attr("parse_seconds", round(parse_s, 2))
            trial.set_user_attr("trial_seconds", round(trial_s, 2))

            return metrics["site_energy"], metrics["ashrae55_uncomfortable_hours"]
        except optuna.TrialPruned:
            raise
        except Exception as exc:
            if log:
                log.info(f"  Trial failed: {exc}")
            else:
                tech_print(f"[optimize] Trial {trial.number} failed: {exc}")
            raise optuna.TrialPruned(str(exc)) from exc

    return objective


def run_optimization(
    base_idf: Path,
    epw_path: Path,
    n_trials: int,
    out_dir: Path,
    trials_root: Path | None = None,
    *,
    log: ProgressLogger | None = None,
    fresh: bool = False,
    config: dict | None = None,
    refine_context: dict | None = None,
) -> optuna.Study:
    config = config or load_param_config()
    refine_context = refine_context or config.get("refine")
    study_name = study_name_from_config(config)
    trials_root = trials_root or (PROJECT_ROOT / "trials")
    trials_root.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    if fresh:
        try:
            optuna.delete_study(study_name=study_name, storage=STORAGE_URL)
            if log:
                log.info("Starting a fresh study (previous run for this study cleared).")
            else:
                tech_print(f"[optimize] Deleted previous study '{study_name}'")
        except KeyError:
            if log:
                log.info("Starting a fresh study.")
            else:
                tech_print(f"[optimize] No previous study '{study_name}' to clear.")

    if log:
        set_client_quiet(True)

    study = optuna.create_study(
        directions=["minimize", "minimize"],
        storage=STORAGE_URL,
        study_name=study_name,
        load_if_exists=True,
    )

    completed_before = len(
        [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
    )
    trials_to_run = max(0, n_trials - completed_before)

    if log:
        log.info(f"Study:             {study_name}")
        if refine_context:
            log.info(
                f"Refine parent:     trial {refine_context.get('parent_trial_number')} "
                f"from {refine_context.get('parent_study')}"
            )
        log.info(f"Design parameters: {', '.join(parameter_names(config))}")
        log.info(f"Already completed: {completed_before}")
        log.info(f"Will run now:      {trials_to_run}")
        if trials_to_run:
            est_min = trials_to_run * 3
            log.info(f"Estimated time:    ~{est_min}–{est_min + trials_to_run * 2} min")
    else:
        tech_print(
            f"[optimize] Study '{study_name}' loaded. "
            f"Completed trials so far: {completed_before}. "
            f"Running {trials_to_run} more to reach target total {n_trials}."
        )

    if trials_to_run == 0:
        msg = "Target trial count already reached — exporting current results."
        if log:
            log.info(msg)
        else:
            tech_print(f"[optimize] {msg}")
        export_pareto_results(study, out_dir, config)
        export_all_trials(study, out_dir, config)
        write_summary(
            study, out_dir, config,
            base_idf=base_idf, epw_path=epw_path, total_seconds=0.0, log=log,
            refine_context=refine_context,
        )
        return study

    objective = build_objective(
        base_idf,
        epw_path,
        trials_root,
        config,
        log=log,
        target_total=n_trials,
        completed_before=completed_before,
        refine_context=refine_context,
    )
    start = time.perf_counter()

    def _handle_interrupt(signum, frame):  # noqa: ARG001
        elapsed = time.perf_counter() - start
        if log:
            log.blank()
            log.info("Interrupted — progress saved. Re-run to continue.")
            log.info(f"Time so far: {format_duration(elapsed)}")
        else:
            tech_print("\n[optimize] Interrupted — study state saved to prototype_study.db")
        export_pareto_results(study, out_dir, config)
        export_all_trials(study, out_dir, config)
        write_summary(
            study, out_dir, config,
            base_idf=base_idf, epw_path=epw_path, total_seconds=elapsed, log=log,
            refine_context=refine_context,
        )
        raise SystemExit(130)

    previous_handler = signal.signal(signal.SIGINT, _handle_interrupt)
    try:
        if log:
            optuna.logging.set_verbosity(optuna.logging.WARNING)
        study.optimize(objective, n_trials=trials_to_run, catch=(Exception,))
    finally:
        signal.signal(signal.SIGINT, previous_handler)

    elapsed = time.perf_counter() - start
    completed_after = len(
        [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
    )
    new_trials = completed_after - completed_before

    export_pareto_results(study, out_dir, config)
    export_all_trials(study, out_dir, config)
    write_summary(
        study, out_dir, config,
        base_idf=base_idf, epw_path=epw_path, total_seconds=elapsed, log=log,
        refine_context=refine_context,
    )

    if log:
        log.blank()
        log.banner("DONE")
        if refine_context:
            parent = refine_context.get("parent_trial_number")
            log.info(
                f"Parent (seed): Trial {parent} — "
                f"{refine_context.get('parent_site_energy_kwh'):,.1f} kWh, "
                f"{refine_context.get('parent_ashrae55_uncomfortable_hours'):,.1f} ASHRAE h"
            )
        log.info(f"Finished in {format_duration(elapsed)} ({new_trials} new trials)")
        log.info(f"Best trade-offs: {out_dir / 'pareto_results.csv'}")
        log.info(f"All trials:      {out_dir / 'all_trials.csv'}")
    else:
        tech_print(
            f"[optimize] Finished in {elapsed:.1f}s ({new_trials} new completed trials)"
        )

    return study


def main() -> None:
    config = load_param_config()
    default_trials = recommended_trials(config)

    parser = argparse.ArgumentParser(description="Optuna optimization loop (Piece 4)")
    parser.add_argument(
        "--base",
        default=str(BASE_IDF),
        help='Base IDF path (default: "Type II Quarter.idf")',
    )
    parser.add_argument("--epw", required=True, help="Path to EPW weather file")
    parser.add_argument(
        "--n-trials",
        type=int,
        default=default_trials,
        help=f"Total trials to run (default from params.yaml: {default_trials})",
    )
    parser.add_argument(
        "--out",
        default=str(PROJECT_ROOT / "results"),
        help="Directory for result CSVs",
    )
    parser.add_argument(
        "--trials-root",
        default=str(PROJECT_ROOT / "trials"),
        help="Root directory for per-trial IDF/output folders",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Delete previous study DB and start from trial 1",
    )
    parser.add_argument(
        "--params",
        default=str(PROJECT_ROOT / "params.yaml"),
        help="Path to parameter bounds YAML",
    )
    args = parser.parse_args()

    config = load_param_config(Path(args.params))
    base_idf = Path(args.base).resolve()
    epw_path = Path(args.epw).resolve()
    out_dir = Path(args.out).resolve()
    trials_root = Path(args.trials_root).resolve()

    if not base_idf.is_file():
        print(f"Base IDF not found: {base_idf}", file=sys.stderr)
        raise SystemExit(1)
    if not epw_path.is_file():
        print(f"EPW not found: {epw_path}", file=sys.stderr)
        raise SystemExit(1)

    run_optimization(
        base_idf,
        epw_path,
        args.n_trials,
        out_dir,
        trials_root,
        fresh=args.fresh,
        config=config,
    )


if __name__ == "__main__":
    main()
