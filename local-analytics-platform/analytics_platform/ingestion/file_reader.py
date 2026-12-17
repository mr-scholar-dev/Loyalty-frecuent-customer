"""Read CSV / Excel / Parquet files as raw text.

Files are opened read-only. Every value is returned as ``str`` (or ``None``) so
the bronze layer stores exactly what was in the file; typing happens later and
is logged.
"""

from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path
from typing import Any

from xml.etree import ElementTree as ET

import pandas as pd

from .xlsx import XlsxError, read_xlsx

_IGNORED_PREFIXES = ("~$", ".~lock", ".")
_IGNORED_SUFFIXES = (".tmp", ".part", ".crdownload", ".partial")


class FileReadError(ValueError):
    """The file could not be parsed into a table."""


def is_ignored(path: Path) -> bool:
    """Temporary/lock/hidden files created by Excel, browsers or copy tools."""
    name = path.name
    return name.startswith(_IGNORED_PREFIXES) or name.lower().endswith(_IGNORED_SUFFIXES)


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:  # read-only
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _to_raw(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, float) and pd.isna(v):
        return None
    if v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return v.isoformat(sep=" ")
    return str(v)


def _as_raw_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame({str(c): df[c].map(_to_raw).astype(object) for c in df.columns})
    out.columns = [str(c) for c in df.columns]
    return out


def _decode(data: bytes, encodings: list[str]) -> tuple[str, str]:
    last: Exception | None = None
    for enc in encodings:
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError as exc:
            last = exc
    raise FileReadError(f"Could not decode file with encodings {encodings}: {last}")


def _sniff_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def read_csv_bytes(data: bytes, delimiter: str = "auto", encodings: list[str] | None = None) -> pd.DataFrame:
    text, _ = _decode(data, encodings or ["utf-8-sig", "latin-1"])
    if not text.strip():
        raise FileReadError("File is empty")
    sep = _sniff_delimiter(text[:65536]) if delimiter == "auto" else delimiter
    try:
        df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False, na_filter=False)
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise FileReadError(f"CSV could not be parsed: {exc}") from exc
    return _as_raw_frame(df)


def read_excel_bytes(data: bytes, sheet: int | str = 0) -> pd.DataFrame:
    """Built-in reader (no openpyxl needed): identical raw values in every environment."""
    try:
        df = read_xlsx(data, sheet)
    except (XlsxError, KeyError, ET.ParseError, ValueError) as exc:
        raise FileReadError(f"Excel file could not be read: {exc}") from exc
    return _as_raw_frame(df)


def read_parquet_bytes(data: bytes) -> pd.DataFrame:
    try:
        df = pd.read_parquet(io.BytesIO(data))
    except ImportError as exc:
        raise FileReadError("Reading Parquet requires the 'pyarrow' package, which is not available "
                            "in this environment. Save the file as CSV or Excel instead.") from exc
    except Exception as exc:
        raise FileReadError(f"Parquet file could not be read: {exc}") from exc
    return _as_raw_frame(df)


def read_bytes(
    data: bytes,
    file_name: str,
    *,
    delimiter: str = "auto",
    encodings: list[str] | None = None,
    excel_sheet: int | str = 0,
) -> pd.DataFrame:
    """Parse file content according to its extension; all values as text."""
    suffix = Path(file_name).suffix.lower()
    if suffix == ".csv":
        df = read_csv_bytes(data, delimiter, encodings)
    elif suffix in (".xlsx", ".xlsm"):
        df = read_excel_bytes(data, excel_sheet)
    elif suffix == ".parquet":
        df = read_parquet_bytes(data)
    else:
        raise FileReadError(f"Unsupported file type '{suffix}'")
    if df.shape[1] == 0:
        raise FileReadError("File has no columns")
    return df


def read_raw(path: Path, **kwargs: Any) -> tuple[pd.DataFrame, str]:
    """Read a file once (read-only) and return the raw frame and its SHA-256."""
    data = path.read_bytes()
    return read_bytes(data, path.name, **kwargs), sha256_bytes(data)
