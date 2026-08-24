# Building Energy Optimizer

Multi-objective design optimization for EnergyPlus building models using **Optuna**.  
Edit envelope and HVAC parameters, run annual simulations, and explore trade-offs between **site energy** and **thermal comfort**.

Built and validated on the **Type II Quarter** prototype model (84 zones, EnergyPlus 9.4.0) before scaling to larger models such as `baxy.idf`.

---

## Features

| Feature | Description |
|---------|-------------|
| **7 design parameters** | Cooling setpoint, SHGC, wall/roof/glazing U-values, lighting power density (LPD), COP |
| **Multi-objective search** | Minimize site energy **and** ASHRAE 55 uncomfortable hours |
| **YAML-driven bounds** | Change search space in `params.yaml` — no Python edits required |
| **Client launcher** | Double-click `Run Optimization.bat` with guided prompts |
| **Live energy reports** | Site/Source Energy and End Uses tables after every trial |
| **Refine mode** | Hyperparameter-style coarse → fine search around a chosen trial |
| **Resumable studies** | SQLite-backed Optuna storage; interrupt and continue later |
| **Pareto export** | CSV summaries for all trials and non-dominated solutions |

---

## Architecture

### High-level pipeline

```mermaid
flowchart LR
    subgraph Input
        IDF["Base IDF\n(Type II Quarter.idf)"]
        EPW["Weather EPW"]
        YAML["params.yaml"]
    end

    subgraph Orchestration
        RUN["run.py / Run Optimization.bat"]
        OPT["optimize.py\n(Optuna loop)"]
        REF["refine.py\n(local search)"]
    end

    subgraph PerTrial["Per trial"]
        MOD["modify_idf.py\n(eppy parametric edit)"]
        EP["run_energyplus.py"]
        PAR["parse_results.py"]
    end

    subgraph Output
        CSV["results/*.csv"]
        LOG["results/run_log.txt"]
        DB["prototype_study.db"]
    end

    YAML --> RUN
    IDF --> RUN
    EPW --> RUN
    RUN --> OPT
    RUN --> REF
    REF --> OPT
    OPT --> MOD
    MOD --> EP
    EP --> PAR
    PAR --> OPT
    OPT --> CSV
    OPT --> LOG
    OPT --> DB
```

### Single-trial data flow

```mermaid
sequenceDiagram
    participant O as optimize.py
    participant M as modify_idf.py
    participant E as EnergyPlus
    participant P as parse_results.py
    participant L as progress_log.py

    O->>O: Optuna suggests parameters
    O->>M: apply_params + save trial IDF
    M-->>O: trials/trial_XX/model.idf
    O->>E: run_scenario(idf, epw)
    E-->>O: eplusout.* / eplustbl.csv
    O->>P: extract_metrics + extract_energy_report
    P-->>O: site_energy, ASHRAE55 hours
    O->>L: energy tables + vs-parent (refine)
    O->>O: record objectives in Optuna study
```

### Refine workflow (coarse → fine)

```mermaid
flowchart TD
    A["Mode 1: Broad search\n50 trials from params.yaml"] --> B["Review Pareto front\npareto_results.csv"]
    B --> C["Mode 2: Refine around trial N"]
    C --> D{How to set values?}
    D -->|Auto| E["Seed ± one step\nin params.yaml choices"]
    D -->|Manual| F["Client types\ncomma-separated values"]
    E --> G["10 refine trials\nnew Optuna study"]
    F --> G
    G --> H{"Good enough?"}
    H -->|No| C
    H -->|Yes| I["Final design\nfrom best Pareto row"]
```

### Component map

```mermaid
graph TB
    subgraph Config
        config["config.py"]
        params["params.yaml"]
        pcfg["param_config.py"]
    end

    subgraph Client
        bat["Run Optimization.bat"]
        runpy["run.py"]
        plog["progress_log.py"]
    end

    subgraph Core
        modify["modify_idf.py"]
        runner["run_energyplus.py"]
        parser["parse_results.py"]
        optimize["optimize.py"]
        refine["refine.py"]
    end

    bat --> runpy
    runpy --> optimize
    runpy --> refine
    refine --> optimize
    params --> pcfg
    pcfg --> optimize
    config --> modify
    config --> runner
    optimize --> modify
    optimize --> runner
    optimize --> parser
    runpy --> plog
    optimize --> plog
```

---

## Prerequisites

| Requirement | Notes |
|-------------|-------|
| **Python 3.10+** | Tested on 3.10–3.14 |
| **EnergyPlus 9.4.0** | Must match the IDF version |
| **Windows** | Launcher is `.bat`; core scripts are cross-platform |

Set the EnergyPlus install path (default in `config.py` is `F:/`):

```powershell
$env:ENERGYPLUS_HOME = "F:\"
```

Or edit `DEFAULT_ENERGYPLUS_HOME` in `config.py`.

---

## Installation

```powershell
git clone <your-repo-url>
cd danish

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt
```

Place weather files in `weather/` (`.epw`).  
Place IDF models in the project root.

---

## Quick start (client)

1. Double-click **`Run Optimization.bat`**
2. Follow the on-screen prompts (full walkthrough below)
3. Leave the window open — progress is saved to `results/run_log.txt`

For a **fresh** 7-parameter broad study, choose **Mode 1** and answer **`N`** to “Continue previous run?”

---

## Interactive walkthrough (bat window)

This section shows exactly what you see in the console when using **`Run Optimization.bat`**.

### Startup (both modes)

```
========================================================
  Building Energy Optimizer
========================================================
Started: 24 Aug 2026, 08:15 AM

EnergyPlus found: F:\

Available model files:
  1. Type II Quarter.idf (recommended)
  2. baxy.idf (param edits not configured)
Choose model file number [1]: 1
Using model: Type II Quarter.idf

Available weather files:
  1. IND_PB_Chandigarh.Iafb.421050_TMYx.2009-2023.epw
  2. IND_MAHARASHTRA_SHOLAPUR_ISHRAE.epw
Choose weather file number [1]: 1
Using: IND_PB_Chandigarh.Iafb.421050_TMYx.2009-2023.epw

Mode:
  1. New / continue broad search
  2. Refine around a previous trial
Choose mode [1]:
```

---

### Mode 1 — Broad search

After choosing **Mode 1**:

```
Parameters (7): cooling_setpoint_c, shgc, wall_u_value, roof_u_value, glazing_u_value, lpd, cop
Edit params.yaml to change design bounds.

How many design trials to run? [50]: 50
Continue previous run? (Y = continue, N = start fresh) [Y]: N

Starting optimization...
(You can close this window later with Ctrl+C — progress is saved.)
```

- **50** trials is the default from `params.yaml` (`recommended_trials: 50`)
- Answer **`N`** for a fresh study when switching to the 7-parameter setup
- Answer **`Y`** to resume an interrupted run (same study name)

---

### Mode 2 — Refine around a trial

After choosing **Mode 2** (requires a completed broad search first):

```
Previous study: type_ii_quarter_multi_param (50 completed trials)

Best trade-offs so far:
  Trial 18: 101,804.8 kWh | 8,065.5 ASHRAE h (cooling_setpoint_c=25.0, shgc=0.400, ...)
  Trial 22: 101,176.2 kWh | 8,101.0 ASHRAE h (cooling_setpoint_c=25.0, shgc=0.500, ...)

Refine around which trial number?: 22
Seed: Trial 22: 101,176.2 kWh | 8,101.0 ASHRAE h (cooling_setpoint_c=25.0, shgc=0.500, ...)

How should refine values be chosen?
  1. Auto neighborhood (around seed +/- one step)
  2. I will type discrete values myself
Choose refine method [1]:
```

#### Option A — Auto neighborhood (press `1` or Enter)

Uses the seed trial ± **one step** in the lists from `params.yaml`. No typing required.

Example for seed trial 22 (`shgc=0.5`, `wall_u=0.3`, `roof_u=0.2`, …):

```
Auto neighborhood (discrete):
  cooling_setpoint_c: [24.0, 25.0]
  shgc: [0.45, 0.5, 0.6]
  wall_u_value: [0.3, 0.4]
  roof_u_value: [0.14, 0.2, 0.24]
  glazing_u_value: [2.0, 3.0]
  lpd: [3, 4]
  cop: [3.8]

How many refine trials to run? [10]: 10
Continue previous run? (Y = continue, N = start fresh) [N]: N

Starting refine optimization...
Study:             type_ii_quarter_multi_param_refine_t22
Refine parent:     trial 22 from type_ii_quarter_multi_param
Already completed: 0
Will run now:      10
Estimated time:    ~30-50 min
```

> **Note:** Auto mode only uses values already listed in `params.yaml`. For denser steps (e.g. `0.25, 0.30, 0.35`), use **Option B** or add those choices to `params.yaml` first.

#### Option B — Type discrete values yourself (press `2`)

Full control — enter comma-separated candidates per parameter. **Enter** locks that parameter at the seed value.

```
Enter comma-separated values to TRY, or press Enter to LOCK at seed.

cooling_setpoint_c [seed=25.0] values or Enter to lock: 25
  -> [25.0]  (locked)

shgc [seed=0.5] values or Enter to lock: 0.45, 0.5, 0.55
  -> [0.45, 0.5, 0.55]

wall_u_value [seed=0.3] values or Enter to lock: 0.25, 0.3, 0.35
  -> [0.25, 0.3, 0.35]

roof_u_value [seed=0.2] values or Enter to lock: 0.18, 0.2, 0.22
  -> [0.18, 0.2, 0.22]

glazing_u_value [seed=3.0] values or Enter to lock: 3
  -> [3.0]  (locked)

lpd [seed=3] values or Enter to lock:
  -> [3]  (locked)

cop [seed=3.8] values or Enter to lock:
  -> [3.8]  (locked)

Confirm refine search space:
  cooling_setpoint_c: [25.0]
  shgc: [0.45, 0.5, 0.55]
  wall_u_value: [0.25, 0.3, 0.35]
  roof_u_value: [0.18, 0.2, 0.22]
  glazing_u_value: [3.0]
  lpd: [3]
  cop: [3.8]
OK? (Y/N) [Y]: Y

How many refine trials to run? [10]: 10
Continue previous run? (Y = continue, N = start fresh) [N]: N
```

Settings are saved to **`results/refine_t22_params.yaml`** for reproducibility.

---

### During each refine trial

Same energy tables as broad search, plus parent comparison:

```
--------------------------------------------------------
Trial 1 of 10  (refine around trial 22)
--------------------------------------------------------
  Settings: cooling_setpoint_c=25.0, shgc=0.450, wall_u_value=0.300, ...
  Parent seed: trial 22 (cooling_setpoint_c=25.0, shgc=0.500, ...)

  Adjusting design settings...              8s
  Running building simulation...            2m 14s
  Reading results...                        1s

  Site and Source Energy
  ------------------------------------------------------
                           Total [kWh]      kWh/m2  kWh/m2 cond.
  Total Site Energy         100,912.40      100.10        165.20
  Net Site Energy           100,912.40      100.10        165.20
  Total Source Energy       320,589.10      317.98        524.10
  Net Source Energy         320,589.10      317.98        524.10

  End Uses
  ------------------------------------------------------
                             Electricity   Natural Gas
                                   [kWh]         [kWh]
  Heating                       3,400.00          0.00
  Cooling                      35,800.00          0.00
  Interior Lighting            30,732.74          0.00
  Exterior Lighting             3,066.00          0.00
  Interior Equipment           28,420.94          0.00
  Exterior Equipment                0.00          0.00
  Fans                          6,014.62          0.00
  Pumps                             0.00          0.00
  Heat Rejection                    0.00          0.00
  Total End Uses              100,912.40          0.00

  ASHRAE 55 uncomfortable hours: 8,088.0
  vs parent trial 22: energy -0.3% | comfort -13.0 h
  Trial total:                              2m 23s
```

The **`vs parent`** line answers: *“Is this trial better than the design we locked onto?”*
- Negative energy % → lower kWh (better)
- Negative comfort h → fewer uncomfortable hours (better)

---

### End of refine stage

```
========================================================
  DONE
========================================================
Parent (seed): Trial 22 — 101,176.2 kWh, 8,101.0 ASHRAE h
Finished in 42m (10 new trials)
Best trade-offs: results\pareto_results.csv
All trials:      results\all_trials.csv

You can open the results folder now.
Press Enter to close...
```

Check **`results/pareto_results.csv`** for the best refine trade-offs.  
Re-run the launcher, choose **Mode 2** again, and refine around the new best trial if you want to polish further.

---

### Example cascade (ML-style hyperparameter tuning)

| Stage | Mode | Action | Trials |
|-------|------|--------|--------|
| 1 — Coarse | **1** Broad | Full `params.yaml` space | 50 |
| 2 — Fine | **2** Refine trial 22 | Auto or typed neighborhood | 10 |
| 3 — Final | **2** Refine trial 7 | Manual: `shgc: 0.42, 0.45, 0.48`, lock rest | 3 |

**Stage 3 example prompts:**

```
Choose mode [1]: 2
Refine around which trial number?: 7

Choose refine method [1]: 2

shgc [seed=0.45] values or Enter to lock: 0.42, 0.45, 0.48
wall_u_value [seed=0.3] values or Enter to lock:        ← Enter locks
roof_u_value [seed=0.2] values or Enter to lock:        ← Enter locks
... (lock remaining parameters with Enter)

How many refine trials to run? [10]: 3
```

Each refine stage creates a **separate Optuna study** (`…_refine_t22`, `…_refine_t7`, …). Your original 50-trial coarse study is never deleted.

---

## Refine mode (summary)

After a broad search, **Mode 2** zooms in on a promising trial:

| Step | What happens |
|------|----------------|
| Pick trial | Choose from Pareto list (e.g. trial 22) |
| Set search space | **Auto** (± one step in `params.yaml`) or **Manual** (type values) |
| Run N trials | Default 10; use 3 for final polish |
| Compare | Every trial shows `vs parent trial N` |
| Save | `results/refine_tN_params.yaml` + `trials/tN/trial_XX/` |

Typical cascade: **50 broad → 10 refine → 3 final**.

Saved artifacts:

| File | Purpose |
|------|---------|
| `results/refine_t22_params.yaml` | Exact refine search space used |
| `trials/t22/trial_XX/` | Refine trial IDFs and EnergyPlus output |
| Optuna study `type_ii_quarter_multi_param_refine_t22` | Separate study; coarse study preserved |

---

## Quick start (CLI)

```powershell
cd danish
$env:ENERGYPLUS_HOME = "F:/"

# Broad search — 50 trials, fresh study
python optimize.py `
  --base "Type II Quarter.idf" `
  --epw "weather/IND_PB_Chandigarh.Iafb.421050_TMYx.2009-2023.epw" `
  --n-trials 50 `
  --fresh

# Re-parse existing trial outputs without re-running EnergyPlus
python parse_results.py --all-trials

# Test parametric IDF editing (3 sample parameter sets)
python modify_idf.py --test
```

---

## Design parameters

Configured in **`params.yaml`**. Current prototype space:

| Parameter | IDF target | Example bounds |
|-----------|------------|----------------|
| `cooling_setpoint_c` | Cooling setpoint schedule | 24, 25 °C |
| `shgc` | Glazing solar transmittance | 0.35 – 0.60 |
| `wall_u_value` | AAC block insulation thickness | 0.3 – 0.8 W/m²K |
| `roof_u_value` | Roof screed thickness | 0.14 – 0.32 W/m²K |
| `glazing_u_value` | Glazing thickness / conductivity presets | 1.5, 2.0, 3.0 W/m²K |
| `lpd` | All zone `Lights` W/m² | 3, 4, 5 |
| `cop` | DX coil rated COP | 3.8 (fixed) |

> U-values are **nominal targets**. `modify_idf.py` maps them to material thickness via inverse scaling from baseline conductance — not direct IDF U-value fields.

Full categorical grid = **2 × 5 × 6 × 4 × 3 × 3 = 2,160** combinations → use Optuna sampling, not brute force.

---

## Optimization objectives

| Objective | Source | Direction |
|-----------|--------|-----------|
| **Site energy** | `Electricity:Facility` + `NATURALGAS:Facility` (run period, J) | Minimize |
| **ASHRAE 55 uncomfortable hours** | `eplustbl.csv` — *Time Not Comfortable Based on Simple ASHRAE 55-2004* | Minimize |

Optuna returns a **Pareto front**: designs where improving one objective would worsen the other.

---

## Output files

| Path | Description |
|------|-------------|
| `results/pareto_results.csv` | Non-dominated trials with parameters and metrics |
| `results/all_trials.csv` | Every completed trial |
| `results/summary.txt` | Human-readable run summary |
| `results/run_log.txt` | Full console log with energy tables |
| `prototype_study.db` | Optuna SQLite storage (resumable) |
| `trials/trial_XX/output/` | Per-trial EnergyPlus outputs |

### Console output per trial

After each simulation you see formatted tables parsed from `eplustbl.csv`:

- **Site and Source Energy** (total kWh, kWh/m²)
- **End Uses** (Electricity and Natural Gas by category)
- ASHRAE 55 uncomfortable hours

---

## Project structure

```
danish/
├── Run Optimization.bat      # Client double-click launcher
├── run.py                    # Interactive prompts (IDF, EPW, mode, refine)
├── optimize.py               # Optuna multi-objective loop
├── refine.py                 # Refine-around-trial workflow
├── modify_idf.py             # Parametric IDF editor (eppy)
├── run_energyplus.py         # EnergyPlus runner
├── parse_results.py          # Metrics + energy report parser
├── param_config.py           # YAML loader + Optuna suggest
├── progress_log.py           # Console + file logging
├── config.py                 # Paths, EnergyPlus home
├── params.yaml               # Parameter search space
├── requirements.txt
├── Type II Quarter.idf       # Prototype model (84 zones) — parametric edits wired
├── baxy.idf                  # Target model (480 zones) — not yet wired for edits
└── weather/                  # EPW weather files
```

---

## Performance (prototype)

On **Type II Quarter** with Chandigarh EPW, observed run times:

| Stage | Time |
|-------|------|
| Per trial | ~2–4 min |
| 50-trial broad search | ~1–4 hours |
| IDF load + edit (eppy) | ~7–15 s |

The 480-zone `baxy.idf` will be substantially slower and requires separate parametric wiring in `modify_idf.py`.

---

## Extending the pipeline

### Add or change parameters

Edit `params.yaml` only. Restart optimization with `--fresh` or a new `study_name` if bounds change mid-study.

### Wire a new IDF model

1. Add object names to `modify_idf.py` (schedules, materials, coils, etc.)
2. Add the filename to `PARAMETRIC_IDF_NAMES` in `config.py`
3. Validate with `python modify_idf.py --test`

### Change objectives

Edit `extract_metrics()` in `parse_results.py` and the `directions` in `optimize.py`.

---

## Known limitations

- **Parametric edits** are configured for `Type II Quarter.idf` only. Selecting `baxy.idf` in the launcher runs EnergyPlus but design parameters may not apply correctly.
- **Weather vs site**: the prototype IDF site may differ from the EPW location (e.g. Solapur model with Chandigarh weather). Align weather with the intended site for production runs.
- **Categorical search space**: “finer” refinement requires denser choices in YAML or switching parameters to `type: float` with min/max.
- **Do not commit run artifacts**: `trials/`, `results/`, and `prototype_study.db` are gitignored — regenerate locally after clone.

---

## Troubleshooting

| Issue | Fix |
|-------|-----|
| `energyplus.exe not found` | Set `ENERGYPLUS_HOME` to your install directory |
| Pareto front has 1 row | Second objective may not vary enough; check `eplustbl.csv` ASHRAE 55 row |
| Optuna study confusion after param change | Use `--fresh` or a new `study_name` in `params.yaml` |
| Slow first IDF load | Normal for large models with eppy (~7+ s) |
| Interrupted run | Re-launch and choose **Y** to continue (same study name) |

---

## License

Add your license here before public release.

---

## Acknowledgments

- [EnergyPlus](https://energyplus.net/) — building energy simulation
- [Optuna](https://optuna.org/) — hyperparameter / multi-objective optimization
- [eppy](https://github.com/santoshphilip/eppy) — IDF programmatic editing
