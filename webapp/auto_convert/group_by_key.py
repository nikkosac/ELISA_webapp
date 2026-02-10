from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Group converted plate values by key label and output as rows."
        )
    )
    parser.add_argument(
        "--converted",
        required=True,
        help="Input converted Excel file path (.xlsx).",
    )
    parser.add_argument(
        "--key",
        required=True,
        help="Key CSV plate map with labels.",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output Excel file path (default: <converted>_grouped.xlsx).",
    )
    parser.add_argument(
        "--mode",
        choices=["full", "split"],
        default="full",
        help=(
            "Grouping mode: 'full' uses entire key label; 'split' groups by "
            "selected word positions."
        ),
    )
    parser.add_argument(
        "--x-words",
        default=None,
        help=(
            "Comma-separated 1-based word positions for X group (split mode). "
            "Example: 1 or 2,3"
        ),
    )
    parser.add_argument(
        "--y-words",
        default=None,
        help=(
            "Comma-separated 1-based word positions for Y group (split mode). "
            "Example: 2,3"
        ),
    )
    parser.add_argument(
        "--sheet",
        default=0,
        help="Sheet name or index for converted input (default: 0, first sheet).",
    )
    return parser.parse_args()


def to_int_if_digit(value: str | int) -> str | int:
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and value.isdigit() else value


def read_key_plate(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, header=0, index_col=0, dtype=object)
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


def normalize_key(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and np.isnan(value):
        return ""
    return str(value).strip()


def parse_positions(value: str | None) -> list[int]:
    if value is None:
        return []
    positions: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if part == "0":
            raise ValueError("Word positions are 1-based and cannot be 0.")
        if not (part.lstrip("-").isdigit()):
            raise ValueError(f"Invalid word position: {part}")
        positions.append(int(part))
    return positions


def build_label(words: list[str], positions: list[int]) -> str:
    if not positions:
        return ""
    selected = []
    for pos in positions:
        if pos == 0:
            return ""
        if pos > 0:
            idx = pos - 1
        else:
            idx = len(words) + pos
        if idx < 0 or idx >= len(words):
            return ""
        selected.append(words[idx])
    return " ".join(selected)


def main() -> None:
    args = parse_args()

    converted_path = Path(args.converted)
    key_path = Path(args.key)
    if not converted_path.exists():
        raise FileNotFoundError(f"Converted file not found: {converted_path}")
    if not key_path.exists():
        raise FileNotFoundError(f"Key file not found: {key_path}")

    sheet = to_int_if_digit(args.sheet)
    output_path = (
        Path(args.output)
        if args.output
        else converted_path.with_name(f"{converted_path.stem}_grouped.xlsx")
    )

    data_df = pd.read_excel(converted_path, sheet_name=sheet, header=None)
    data_df = data_df.apply(pd.to_numeric, errors="coerce")
    if data_df.shape[0] < 8 or data_df.shape[1] < 12:
        raise ValueError("Converted plate must be at least 8x12.")
    data_df = data_df.iloc[:8, :12]

    key_df = read_key_plate(key_path)
    key_df = key_df.apply(lambda col: col.map(normalize_key))

    if args.mode == "full":
        groups: dict[str, list[float]] = {}
        for row_idx in range(8):
            for col_idx in range(12):
                key_label = key_df.iat[row_idx, col_idx]
                value = data_df.iat[row_idx, col_idx]
                groups.setdefault(key_label, []).append(value)

        max_len = max((len(values) for values in groups.values()), default=0)
        rows = []
        for key_label, values in groups.items():
            row = [key_label] + values + [np.nan] * (max_len - len(values))
            rows.append(row)

        columns = ["key"] + [f"value_{i+1}" for i in range(max_len)]
        output_df = pd.DataFrame(rows, columns=columns)
        output_df.to_excel(output_path, index=False)
        return

    x_positions = parse_positions(args.x_words)
    y_positions = parse_positions(args.y_words)
    if not x_positions or not y_positions:
        raise ValueError("Split mode requires --x-words and --y-words.")

    groups: dict[str, dict[str, list[float]]] = {}
    x_order: list[str] = []
    y_order: list[str] = []
    missing_groups: dict[str, list[float]] = {}

    for row_idx in range(8):
        for col_idx in range(12):
            full_label = key_df.iat[row_idx, col_idx]
            words = full_label.split()
            x_label = build_label(words, x_positions)
            y_label = build_label(words, y_positions)
            value = data_df.iat[row_idx, col_idx]

            if not x_label or not y_label:
                missing_groups.setdefault(full_label, []).append(value)
                continue

            if x_label not in groups:
                groups[x_label] = {}
                x_order.append(x_label)
            if y_label not in groups[x_label]:
                groups[x_label][y_label] = []
            if y_label not in y_order:
                y_order.append(y_label)
            groups[x_label][y_label].append(value)

    x_rep_counts: dict[str, int] = {}
    for x_label in x_order:
        max_len = 0
        for y_label in y_order:
            values = groups.get(x_label, {}).get(y_label, [])
            max_len = max(max_len, len(values))
        x_rep_counts[x_label] = max_len

    header_row_1 = [""]
    header_row_2 = [""]
    for x_label in x_order:
        rep_count = x_rep_counts[x_label]
        header_row_1.extend([x_label] * rep_count)
        header_row_2.extend([f"rep{i+1}" for i in range(rep_count)])

    rows = [header_row_1, header_row_2]

    for y_label in y_order:
        row = [y_label]
        for x_label in x_order:
            values = groups.get(x_label, {}).get(y_label, [])
            rep_count = x_rep_counts[x_label]
            row.extend(values + [np.nan] * (rep_count - len(values)))
        rows.append(row)

    if missing_groups:
        rows.append([""])
        max_len = max((len(values) for values in missing_groups.values()), default=0)
        rows.append(["key"] + [f"value_{i+1}" for i in range(max_len)])
        for key_label, values in missing_groups.items():
            row = [key_label] + values + [np.nan] * (max_len - len(values))
            rows.append(row)

    output_df = pd.DataFrame(rows)
    output_df.to_excel(output_path, index=False, header=False)


if __name__ == "__main__":
    main()
