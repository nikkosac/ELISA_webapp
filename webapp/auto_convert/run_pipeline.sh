#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  ./run_pipeline.sh --input <data.xlsx> --key <key.csv> --std-cols <7|8> [--sheet <sheet>]
                    [--group-mode <full|split> --x-words <pos> --y-words <pos>]

Runs:
  1) deduct_570.py to produce <input>_570_deducted.xlsx
  2) convert_4pl.py to produce <input>_570_deducted_converted.xlsx and plot
  3) group_by_key.py to produce <input>_570_deducted_converted_grouped.xlsx
EOF
}

input=""
key=""
std_cols=""
sheet=""
start_row=""
start_col=""
no_subtract="false"
block_rows=""
group_mode=""
x_words=""
y_words=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --input)
      input="$2"
      shift 2
      ;;
    --key)
      key="$2"
      shift 2
      ;;
    --std-cols)
      std_cols="$2"
      shift 2
      ;;
    --sheet)
      sheet="$2"
      shift 2
      ;;
    --start-row)
      start_row="$2"
      shift 2
      ;;
    --start-col)
      start_col="$2"
      shift 2
      ;;
    --no-subtract)
      no_subtract="true"
      shift 1
      ;;
    --block-rows)
      block_rows="$2"
      shift 2
      ;;
    --group-mode)
      group_mode="$2"
      shift 2
      ;;
    --x-words)
      x_words="$2"
      shift 2
      ;;
    --y-words)
      y_words="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage
      exit 1
      ;;
  esac
done

if [[ -z "$input" || -z "$key" || -z "$std_cols" ]]; then
  usage
  exit 1
fi

base="${input%.*}"
deducted="${base}_570_deducted.xlsx"
converted="${deducted%.*}_converted.xlsx"

python_cmd=""
if command -v python3 >/dev/null 2>&1; then
  python_cmd="python3"
elif command -v python >/dev/null 2>&1; then
  python_cmd="python"
else
  echo "Python not found. Install Python 3 or add it to PATH." >&2
  exit 1
fi

deduct_args=()
if [[ -n "$sheet" ]]; then
  deduct_args+=("--sheet" "$sheet")
fi
if [[ -n "$start_row" || -n "$start_col" ]]; then
  deduct_args+=("--start-row" "$start_row" "--start-col" "$start_col")
fi
if [[ -n "$block_rows" ]]; then
  deduct_args+=("--block-rows" "$block_rows")
else
  if [[ "$no_subtract" == "true" ]]; then
    deduct_args+=("--block-rows" "8")
  fi
fi
if [[ "$no_subtract" == "true" ]]; then
  deduct_args+=("--no-subtract")
fi

"$python_cmd" "$(dirname "$0")/deduct_570.py" --input "$input" --output "$deducted" "${deduct_args[@]}"
"$python_cmd" "$(dirname "$0")/convert_4pl.py" --input "$deducted" --key "$key" --std-cols "$std_cols"
group_args=()
if [[ -n "$group_mode" ]]; then
  group_args+=("--mode" "$group_mode")
fi
if [[ -n "$x_words" ]]; then
  group_args+=("--x-words" "$x_words")
fi
if [[ -n "$y_words" ]]; then
  group_args+=("--y-words" "$y_words")
fi

"$python_cmd" "$(dirname "$0")/group_by_key.py" --converted "$converted" --key "$key" "${group_args[@]}"
