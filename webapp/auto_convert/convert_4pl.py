from __future__ import annotations

import argparse
import re
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from scipy.optimize import curve_fit


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Fit a 4PL standard curve from deducted data and convert all values."
        )
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Input deducted Excel file path (.xlsx).",
    )
    parser.add_argument(
        "--key",
        required=True,
        help="Key CSV plate map with concentrations.",
    )
    parser.add_argument(
        "--std-cols",
        type=int,
        default=None,
        help="Number of standard columns to use (e.g., 7 or 8).",
    )
    parser.add_argument(
        "--std-positions",
        default=None,
        help=(
            "Semicolon-separated 1-based row,col pairs for standard positions "
            "(e.g., 1,1;1,2;2,1)."
        ),
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output converted Excel file path (default: <input>_converted.xlsx).",
    )
    parser.add_argument(
        "--plot",
        default=None,
        help="Output plot file path (default: <input>_standard_curve.png).",
    )
    parser.add_argument(
        "--sheet",
        default=0,
        help="Sheet name or index for input (default: 0, first sheet).",
    )
    return parser.parse_args()


def to_int_if_digit(value: str | int) -> str | int:
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and value.isdigit() else value


def four_pl(x: np.ndarray, a: float, b: float, c: float, d: float) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        return d + (a - d) / (1.0 + (x / c) ** b)


def invert_four_pl(y: np.ndarray, a: float, b: float, c: float, d: float) -> np.ndarray:
    y = np.asarray(y, dtype=float)
    denominator = y - d
    ratio = np.where(np.abs(denominator) > 1e-12, (a - d) / denominator, np.nan)
    term = ratio - 1.0
    term = np.where(term > 0, term, np.nan)
    return c * (term ** (1.0 / b))


def parse_leading_number(value: object) -> float:
    if value is None:
        return np.nan
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    text = str(value)
    match = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)", text)
    if not match:
        return np.nan
    return float(match.group(1))


def parse_std_positions(value: str | None) -> list[tuple[int, int]]:
    if value is None:
        return []
    positions: list[tuple[int, int]] = []
    tokens = [token.strip() for token in value.replace("|", ";").split(";")]
    for token in tokens:
        if not token:
            continue
        if "," not in token:
            raise ValueError(f"Invalid std position: {token}")
        row_str, col_str = token.split(",", 1)
        if not row_str.isdigit() or not col_str.isdigit():
            raise ValueError(f"Invalid std position: {token}")
        row = int(row_str)
        col = int(col_str)
        if row <= 0 or col <= 0:
            raise ValueError(f"Invalid std position: {token}")
        positions.append((row, col))
    return positions


def read_key_plate(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, header=0, index_col=0, dtype=str)
    df = df.dropna(axis=1, how="all").dropna(axis=0, how="all")
    df = df.loc[:, ~pd.isna(df.columns)]
    df.columns = [str(col).strip() for col in df.columns]
    df.index = df.index.astype(str).str.strip()

    expected_rows = list("ABCDEFGH")
    if all(row in df.index for row in expected_rows):
        df = df.loc[expected_rows]
    else:
        if len(df) < 8:
            raise ValueError(
                "Key file must have at least 8 rows for A-H plate map."
            )
        df = df.iloc[:8]

    if df.shape[1] < 12:
        raise ValueError("Key file must have at least 12 columns (1-12).")
    df = df.iloc[:, :12]
    return df


def require_numeric_block(block: pd.DataFrame, label: str) -> None:
    if block.isna().any().any():
        nan_positions = np.argwhere(block.isna().to_numpy())
        row, col = nan_positions[0]
        raise ValueError(
            f"Non-numeric value in {label} at row {row + 1}, col {col + 1}."
        )


def main() -> None:
    args = parse_args()

    input_path = Path(args.input)
    key_path = Path(args.key)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    if not key_path.exists():
        raise FileNotFoundError(f"Key file not found: {key_path}")

    std_positions = parse_std_positions(args.std_positions)
    if not std_positions:
        if args.std_cols is None:
            raise ValueError("Provide --std-cols or --std-positions.")
        if args.std_cols <= 0 or args.std_cols > 12:
            raise ValueError("--std-cols must be between 1 and 12.")

    sheet = to_int_if_digit(args.sheet)
    output_path = (
        Path(args.output)
        if args.output
        else input_path.with_name(f"{input_path.stem}_converted.xlsx")
    )
    plot_path = (
        Path(args.plot)
        if args.plot
        else input_path.with_name(f"{input_path.stem}_standard_curve.png")
    )

    data_df = pd.read_excel(input_path, sheet_name=sheet, header=None)
    data_df = data_df.apply(pd.to_numeric, errors="coerce")
    if std_positions:
        if data_df.shape[0] < 8 or data_df.shape[1] < 12:
            raise ValueError("Input plate must be at least 8x12.")
    else:
        if data_df.shape[0] < 3 or data_df.shape[1] < args.std_cols:
            raise ValueError("Input plate is too small for standard extraction.")
    if data_df.shape[0] < 8 or data_df.shape[1] < 12:
        raise ValueError("Input plate must be at least 8x12.")
    data_df = data_df.iloc[:8, :12]

    key_df = read_key_plate(key_path)
    key_numeric = key_df.apply(lambda col: col.map(parse_leading_number))

    if std_positions:
        grouped: dict[str, dict[str, list[float] | float]] = {}
        for row, col in std_positions:
            if row > 8 or col > 12:
                raise ValueError("Standard position is outside the 8x12 plate.")
            label = str(key_df.iat[row - 1, col - 1]).strip()
            conc_value = key_numeric.iat[row - 1, col - 1]
            od_value = data_df.iat[row - 1, col - 1]
            if np.isnan(conc_value):
                raise ValueError(
                    f"Non-numeric key value at standard position {row},{col}."
                )
            if np.isnan(od_value):
                raise ValueError(
                    f"Non-numeric data value at standard position {row},{col}."
                )
            if label not in grouped:
                grouped[label] = {"conc": float(conc_value), "od": []}
            else:
                if grouped[label]["conc"] != float(conc_value):
                    raise ValueError(
                        f"Standard label '{label}' has mixed concentrations."
                    )
            grouped[label]["od"].append(float(od_value))

        standard_conc = []
        standard_od = []
        for label, values in grouped.items():
            od_values = values["od"]
            conc_value = values["conc"]
            standard_conc.append(conc_value)
            standard_od.append(float(np.mean(od_values)))

        standard_conc = np.asarray(standard_conc, dtype=float)
        standard_od = np.asarray(standard_od, dtype=float)
    else:
        std_rows = 3
        std_cols = args.std_cols
        standard_conc_block = key_numeric.iloc[:std_rows, :std_cols]
        standard_od_block = data_df.iloc[:std_rows, :std_cols]

        require_numeric_block(standard_conc_block, "key standard concentrations")
        require_numeric_block(standard_od_block, "standard data values")

        standard_conc = standard_conc_block.to_numpy(dtype=float).reshape(-1)
        standard_od = standard_od_block.to_numpy(dtype=float).reshape(-1)

    if np.any(np.isnan(standard_conc)) or np.any(np.isnan(standard_od)):
        raise ValueError("Standard values contain NaNs after processing.")

    if standard_conc.size > 1:
        order = np.argsort(standard_conc)
        standard_conc = standard_conc[order]
        standard_od = standard_od[order]

    positive_conc = standard_conc[standard_conc > 0]
    c0 = float(np.median(positive_conc)) if positive_conc.size else 1.0
    p0 = [np.max(standard_od), 1.0, c0, np.min(standard_od)]
    popt, _ = curve_fit(
        four_pl,
        standard_conc,
        standard_od,
        p0=p0,
        maxfev=10000,
    )

    fitted = four_pl(standard_conc, *popt)
    ss_res = np.sum((standard_od - fitted) ** 2)
    ss_tot = np.sum((standard_od - np.mean(standard_od)) ** 2)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else np.nan

    data_values = data_df.to_numpy(dtype=float)
    converted = invert_four_pl(data_values, *popt)
    converted = np.where(np.isnan(converted) & np.isfinite(data_values), 0.0, converted)
    output_df = pd.DataFrame(converted)
    output_df.to_excel(output_path, index=False, header=False)

    x_min, x_max = float(np.min(standard_conc)), float(np.max(standard_conc))
    x_fit = np.linspace(x_min, x_max, 200)
    y_fit = four_pl(x_fit, *popt)

    fig, ax = plt.subplots(figsize=(6, 4))
    ax.scatter(standard_conc, standard_od, color="#1f77b4", label="Standards")
    ax.plot(x_fit, y_fit, color="#d62728", label="4PL fit")
    ax.set_xlabel("Concentration")
    ax.set_ylabel("Response")
    ax.set_title("4PL Standard Curve")
    ax.text(
        0.05,
        0.95,
        f"R^2 = {r2:.4f}" if not np.isnan(r2) else "R^2 = n/a",
        transform=ax.transAxes,
        va="top",
    )
    ax.legend()
    fig.tight_layout()
    fig.savefig(plot_path, dpi=300)
    plt.close(fig)


if __name__ == "__main__":
    main()
