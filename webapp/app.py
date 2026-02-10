from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from fastapi import Request
import pandas as pd

MAX_TOTAL_UPLOAD_BYTES = 1 * 1024 * 1024
ALLOWED_DATA_EXT = ".xlsx"
ALLOWED_KEY_EXT = ".csv"

app = FastAPI()
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def safe_filename(filename: str) -> str:
    return Path(filename).name


def ensure_extension(filename: str, expected: str) -> None:
    if not filename.lower().endswith(expected):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type for {filename}. Expected {expected}.",
        )


def to_int_if_digit(value: str) -> str | int:
    return int(value) if value.isdigit() else value


def parse_checkbox(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


def run_command(cmd: list[str], timeout: int, env: dict[str, str]) -> None:
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise HTTPException(status_code=500, detail=message or "Pipeline failed.")


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse("index.html", {"request": request})


@app.post("/run")
async def run_pipeline(
    background_tasks: BackgroundTasks,
    data_file: UploadFile = File(...),
    key_file: UploadFile = File(...),
    sheet: str = Form(""),
    start_row: str = Form(""),
    start_col: str = Form(""),
    subtract: str | None = Form(None),
    std_positions: str = Form(""),
    run_conversion: str = Form("yes"),
    group_mode: str = Form("full"),
    x_words: str = Form(""),
    y_words: str = Form(""),
) -> FileResponse:
    ensure_extension(data_file.filename, ALLOWED_DATA_EXT)
    ensure_extension(key_file.filename, ALLOWED_KEY_EXT)

    conversion_enabled = run_conversion.strip().lower() == "yes"
    if conversion_enabled and not std_positions.strip():
        raise HTTPException(
            status_code=400, detail="Select standard cells from the key preview."
        )

    if (start_row.strip() and not start_col.strip()) or (start_col.strip() and not start_row.strip()):
        raise HTTPException(
            status_code=400,
            detail="start_row and start_col must be provided together.",
        )

    if group_mode not in ("full", "split"):
        raise HTTPException(status_code=400, detail="Invalid group_mode.")

    do_subtract = parse_checkbox(subtract)
    block_rows = 16 if do_subtract else 8

    data_bytes = await data_file.read()
    key_bytes = await key_file.read()
    total_size = len(data_bytes) + len(key_bytes)
    if total_size > MAX_TOTAL_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail="Total upload size exceeds 1 MB limit.",
        )

    job_dir = Path(tempfile.mkdtemp(prefix="auto_convert_"))
    try:
        data_name = safe_filename(data_file.filename)
        key_name = safe_filename(key_file.filename)
        data_path = job_dir / data_name
        key_path = job_dir / key_name
        data_path.write_bytes(data_bytes)
        key_path.write_bytes(key_bytes)

        deducted_path = data_path.with_name(f"{data_path.stem}_570_deducted.xlsx")
        converted_path = deducted_path.with_name(
            f"{deducted_path.stem}_converted.xlsx"
        )
        plot_path = deducted_path.with_name(
            f"{deducted_path.stem}_standard_curve.png"
        )
        grouped_input = converted_path if conversion_enabled else deducted_path
        grouped_path = grouped_input.with_name(f"{grouped_input.stem}_grouped.xlsx")

        auto_dir = Path(__file__).resolve().parent / "auto_convert"
        python_cmd = sys.executable
        env = os.environ.copy()
        env.setdefault("MPLBACKEND", "Agg")

        deduct_cmd = [
            python_cmd,
            str(auto_dir / "deduct_570.py"),
            "--input",
            str(data_path),
            "--output",
            str(deducted_path),
        ]
        if sheet.strip():
            deduct_cmd.extend(["--sheet", sheet.strip()])
        if start_row.strip() and start_col.strip():
            deduct_cmd.extend(["--start-row", start_row.strip(), "--start-col", start_col.strip()])
        deduct_cmd.extend(["--block-rows", str(block_rows)])
        if not do_subtract:
            deduct_cmd.append("--no-subtract")

        convert_cmd = []
        if conversion_enabled:
            convert_cmd = [
                python_cmd,
                str(auto_dir / "convert_4pl.py"),
                "--input",
                str(deducted_path),
                "--key",
                str(key_path),
                "--std-positions",
                std_positions,
            ]
            if sheet.strip():
                convert_cmd.extend(["--sheet", sheet.strip()])

        group_cmd = [
            python_cmd,
            str(auto_dir / "group_by_key.py"),
            "--converted",
            str(grouped_input),
            "--key",
            str(key_path),
        ]
        if group_mode == "split":
            if not x_words.strip() or not y_words.strip():
                raise HTTPException(
                    status_code=400,
                    detail="Split mode requires x_words and y_words.",
                )
            group_cmd.extend(["--mode", "split", "--x-words", x_words, "--y-words", y_words])

        run_command(deduct_cmd, timeout=120, env=env)
        if conversion_enabled:
            run_command(convert_cmd, timeout=180, env=env)
        run_command(group_cmd, timeout=120, env=env)

        zip_name = f"{data_path.stem}_results.zip"
        zip_path = job_dir / zip_name
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zipf:
            zipf.write(data_path, arcname=data_path.name)
            zipf.write(key_path, arcname=key_path.name)
            for path in (deducted_path, converted_path, plot_path, grouped_path):
                if path.exists():
                    zipf.write(path, arcname=path.name)

        background_tasks.add_task(shutil.rmtree, job_dir, ignore_errors=True)
        return FileResponse(
            zip_path,
            media_type="application/zip",
            filename=zip_name,
        )
    except Exception:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise


@app.post("/preview")
async def preview_data(
    data_file: UploadFile = File(...),
    sheet: str = Form(""),
) -> JSONResponse:
    ensure_extension(data_file.filename, ALLOWED_DATA_EXT)
    data_bytes = await data_file.read()
    if len(data_bytes) > MAX_TOTAL_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail="Data file exceeds 1 MB limit.",
        )

    sheet_value = sheet.strip()
    sheet_param: str | int | None
    if sheet_value:
        sheet_param = to_int_if_digit(sheet_value)
    else:
        sheet_param = 0

    try:
        df = pd.read_excel(
            io.BytesIO(data_bytes),
            sheet_name=sheet_param,
            header=None,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    preview_df = df.copy()
    preview_df = preview_df.where(preview_df.notna(), "")
    rows = preview_df.astype(str).values.tolist()
    return JSONResponse({"rows": rows})


@app.post("/preview_key")
async def preview_key(
    key_file: UploadFile = File(...),
) -> JSONResponse:
    ensure_extension(key_file.filename, ALLOWED_KEY_EXT)
    key_bytes = await key_file.read()
    if len(key_bytes) > MAX_TOTAL_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail="Key file exceeds 1 MB limit.",
        )

    try:
        df = pd.read_csv(io.BytesIO(key_bytes), header=0, index_col=0, dtype=str)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    df = df.dropna(axis=1, how="all").dropna(axis=0, how="all")
    df = df.loc[:, ~pd.isna(df.columns)]
    df.columns = [str(col).strip() for col in df.columns]
    df.index = df.index.astype(str).str.strip()

    df = df.iloc[:8, :12]
    df = df.where(df.notna(), "")

    rows = df.astype(str).values.tolist()
    row_labels = df.index.tolist()
    col_labels = df.columns.tolist()
    return JSONResponse({"rows": rows, "row_labels": row_labels, "col_labels": col_labels})
