from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Locate the marker cell (value=1), extract the 16x12 block below it, "
            "compute pairwise row differences, and save the deducted plate."
        )
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Input Excel file path (.xlsx).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output Excel file path (default: <input>_570_deducted.xlsx).",
    )
    parser.add_argument(
        "--sheet",
        default=0,
        help="Sheet name or index (default: 0, first sheet).",
    )
    parser.add_argument(
        "--start-row",
        type=int,
        default=None,
        help=(
            "1-based row index for the top-left of the data block. "
            "If provided with --start-col, the marker search is skipped."
        ),
    )
    parser.add_argument(
        "--start-col",
        type=int,
        default=None,
        help=(
            "1-based column index for the top-left of the data block. "
            "If provided with --start-row, the marker search is skipped."
        ),
    )
    parser.add_argument(
        "--block-rows",
        type=int,
        default=16,
        help="Number of rows to extract for the data block (default: 16).",
    )
    parser.add_argument(
        "--no-subtract",
        action="store_true",
        help="Skip pairwise subtraction and output the raw 16x12 block.",
    )
    return parser.parse_args()


def to_int_if_digit(value: str | int) -> str | int:
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and value.isdigit() else value


def find_marker(df_numeric: pd.DataFrame) -> tuple[int, int]:
    data = df_numeric.to_numpy()
    positions = np.argwhere(data == 1)
    if positions.size == 0:
        raise ValueError("Marker cell with value 1 not found.")
    row, col = positions[0]
    return int(row), int(col)


def main() -> None:
    args = parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    sheet = to_int_if_digit(args.sheet)
    output_path = (
        Path(args.output)
        if args.output
        else input_path.with_name(f"{input_path.stem}_570_deducted.xlsx")
    )

    df = pd.read_excel(input_path, sheet_name=sheet, header=None)
    df_numeric = df.apply(pd.to_numeric, errors="coerce")

    if (args.start_row is None) != (args.start_col is None):
        raise ValueError("--start-row and --start-col must be provided together.")

    if args.start_row is not None and args.start_col is not None:
        if args.start_row <= 0 or args.start_col <= 0:
            raise ValueError("--start-row and --start-col must be positive integers.")
        start_row = args.start_row - 1
        start_col = args.start_col - 1
    else:
        marker_row, marker_col = find_marker(df_numeric)
        start_row = marker_row + 1
        start_col = marker_col
    if args.block_rows <= 0:
        raise ValueError("--block-rows must be a positive integer.")
    if not args.no_subtract and args.block_rows % 2 != 0:
        raise ValueError("--block-rows must be even when subtraction is enabled.")

    end_row = start_row + args.block_rows
    end_col = start_col + 12

    if end_row > df_numeric.shape[0] or end_col > df_numeric.shape[1]:
        raise ValueError(
            "Data block exceeds sheet bounds. "
            f"Needed rows {start_row}:{end_row}, cols {start_col}:{end_col}, "
            f"sheet shape {df_numeric.shape}."
        )

    block = df_numeric.iloc[start_row:end_row, start_col:end_col]
    if block.shape != (args.block_rows, 12):
        raise ValueError(
            f"Expected {args.block_rows}x12 data block, got {block.shape} instead."
        )

    if args.no_subtract:
        output_df = block.reset_index(drop=True)
    else:
        odd_rows = block.iloc[0::2].reset_index(drop=True)
        even_rows = block.iloc[1::2].reset_index(drop=True)
        output_df = odd_rows - even_rows

    output_df.to_excel(output_path, index=False, header=False)


if __name__ == "__main__":
    main()
