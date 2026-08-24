"""Simple progress logger for client-facing runs (console + file)."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path


def format_duration(seconds: float) -> str:
    """Format seconds as a short human-readable duration."""
    if seconds < 0:
        seconds = 0
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def joules_to_kwh(joules: float) -> float:
    """Convert EnergyPlus Joules to kilowatt-hours."""
    return joules / 3_600_000.0


KEY_END_USE_NAMES = (
    "Heating",
    "Cooling",
    "Interior Lighting",
    "Exterior Lighting",
    "Interior Equipment",
    "Exterior Equipment",
    "Fans",
    "Pumps",
    "Heat Rejection",
    "Total End Uses",
)


def _fmt_num(value: float, width: int = 12) -> str:
    return f"{value:>{width},.2f}"


def format_energy_report(report: dict) -> str:
    """Format Site/Source Energy and End Uses tables for console display."""
    lines: list[str] = []

    site_rows = report.get("site_energy", [])
    if site_rows:
        lines.append("")
        lines.append("  Site and Source Energy")
        lines.append("  " + "-" * 54)
        lines.append(
            f"  {'':24}"
            f"{'Total [kWh]':>12}"
            f"{'kWh/m2':>12}"
            f"{'kWh/m2 cond.':>14}"
        )
        for row in site_rows:
            lines.append(
                f"  {row['name']:<24}"
                f"{_fmt_num(row['total_kwh'])}"
                f"{_fmt_num(row['kwh_per_total_area'])}"
                f"{_fmt_num(row['kwh_per_conditioned_area'], 14)}"
            )

    end_use_rows = report.get("end_uses", [])
    if end_use_rows:
        lines.append("")
        lines.append("  End Uses")
        lines.append("  " + "-" * 54)
        lines.append(
            f"  {'':24}{'Electricity':>14}{'Natural Gas':>14}"
        )
        lines.append(f"  {'':24}{'[kWh]':>14}{'[kWh]':>14}")
        by_name = {str(row["name"]): row for row in end_use_rows}
        for name in KEY_END_USE_NAMES:
            row = by_name.get(name)
            if row is None:
                continue
            elec = float(row["electricity_kwh"])
            gas = float(row["natural_gas_kwh"])
            lines.append(
                f"  {name:<24}"
                f"{_fmt_num(elec, 14)}"
                f"{_fmt_num(gas, 14)}"
            )

    return "\n".join(lines)


class ProgressLogger:
    """Write plain-English status lines to the console and a log file."""

    def __init__(self, log_path: Path | None = None) -> None:
        self.log_path = log_path
        self._file = None
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._file = log_path.open("a", encoding="utf-8")

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def _write(self, message: str = "") -> None:
        print(message, flush=True)
        if self._file is not None:
            self._file.write(message + "\n")
            self._file.flush()

    def banner(self, title: str) -> None:
        line = "=" * 56
        self._write(line)
        self._write(f"  {title}")
        self._write(line)

    def section(self, title: str) -> None:
        self._write("")
        self._write("-" * 56)
        self._write(title)
        self._write("-" * 56)

    def info(self, message: str) -> None:
        self._write(message)

    def block(self, text: str) -> None:
        """Write a multi-line block (preserves blank lines)."""
        if not text:
            return
        for line in text.splitlines():
            self._write(line)

    def step(self, message: str, seconds: float | None = None) -> None:
        if seconds is None:
            self._write(f"  {message}")
        else:
            self._write(f"  {message:<36} {format_duration(seconds)}")

    def blank(self) -> None:
        self._write("")

    def timestamp(self) -> None:
        now = datetime.now().strftime("%d %b %Y, %I:%M %p")
        self._write(f"Started: {now}")

    def __enter__(self) -> ProgressLogger:
        return self

    def __exit__(self, *args) -> None:
        self.close()


# Quiet console output from technical modules when client mode is active.
_client_quiet = False


def set_client_quiet(enabled: bool = True) -> None:
    global _client_quiet
    _client_quiet = enabled


def client_quiet() -> bool:
    return _client_quiet


def tech_print(*args, **kwargs) -> None:
    """Print only when not in client-quiet mode."""
    if not _client_quiet:
        print(*args, **kwargs)
        sys.stdout.flush()
