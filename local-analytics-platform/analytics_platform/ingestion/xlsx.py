"""Minimal .xlsx reader and writer using only the Python standard library.

Why: browser notebooks (JupyterLite / Pyodide) do not ship openpyxl and users
may not be allowed to install packages. Using one built-in reader everywhere
also makes Excel imports produce identical raw values in every environment.

Reader scope: cell values of one worksheet (shared, inline and formula strings,
numbers, booleans, error codes), with numbers formatted as dates converted to
ISO text. Formatting, merged cells and formulas themselves are ignored
(the cached formula result is read).
"""

from __future__ import annotations

import io
import math
import posixpath
import re
import zipfile
from datetime import datetime, timedelta
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import pandas as pd

_BUILTIN_DATE_FORMATS = set(range(14, 23)) | {45, 46, 47}
_CELL_REF = re.compile(r"^([A-Z]+)(\d+)$")


class XlsxError(ValueError):
    pass


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _col_letters(index: int) -> str:
    out = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def _is_date_format(code: str) -> bool:
    cleaned = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code).lower()
    return bool(re.search(r"[dmyhs]", cleaned)) and "general" not in cleaned


def _text(el: ET.Element | None) -> str:
    """Text of a string item: plain <t> or rich-text runs <r><t>; phonetic runs ignored."""
    if el is None:
        return ""
    parts: list[str] = []
    for child in el:
        if child.tag.endswith("}t"):
            parts.append(child.text or "")
        elif child.tag.endswith("}r"):
            t = child.find("{*}t")
            if t is not None:
                parts.append(t.text or "")
    return "".join(parts)


def _serial_to_iso(value: float, date1904: bool) -> str:
    base = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
    dt = base + timedelta(days=value)
    dt = dt.replace(microsecond=0) + (timedelta(seconds=1) if dt.microsecond >= 500000 else timedelta(0))
    return dt.strftime("%Y-%m-%d") if dt.hour == dt.minute == dt.second == 0 else dt.strftime("%Y-%m-%d %H:%M:%S")


def read_xlsx(data: bytes, sheet: int | str = 0) -> pd.DataFrame:
    """Read one worksheet; first non-empty row is the header; all values as text."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise XlsxError("not a valid .xlsx file (it is not a zip archive)") from exc
    names = set(zf.namelist())
    if "xl/workbook.xml" not in names:
        raise XlsxError("not a valid .xlsx file (xl/workbook.xml missing)")

    wb = ET.fromstring(zf.read("xl/workbook.xml"))
    pr = wb.find("{*}workbookPr")
    date1904 = pr is not None and pr.get("date1904") in ("1", "true")
    sheets = [(s.get("name"), s.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"))
              for s in wb.iter() if s.tag.endswith("}sheet")]
    if not sheets:
        raise XlsxError("workbook contains no worksheets")
    if isinstance(sheet, int):
        if sheet >= len(sheets):
            raise XlsxError(f"sheet index {sheet} out of range ({len(sheets)} sheets)")
        _, rid = sheets[sheet]
    else:
        match = [r for n, r in sheets if n == sheet]
        if not match:
            raise XlsxError(f"sheet '{sheet}' not found; sheets: {[n for n, _ in sheets]}")
        rid = match[0]

    rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    target = next((r.get("Target") for r in rels if r.get("Id") == rid), None)
    if not target:
        raise XlsxError("worksheet relationship not found")
    path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))

    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
        shared = [_text(si) for si in sst if si.tag.endswith("}si")]

    date_styles: set[int] = set()
    if "xl/styles.xml" in names:
        st = ET.fromstring(zf.read("xl/styles.xml"))
        custom = {int(n.get("numFmtId")): n.get("formatCode", "") for n in st.iter() if n.tag.endswith("}numFmt")}
        xfs = st.find("{*}cellXfs")
        if xfs is not None:
            for i, xf in enumerate(xf for xf in xfs if xf.tag.endswith("}xf")):
                fid = int(xf.get("numFmtId", "0"))
                if fid in _BUILTIN_DATE_FORMATS or (fid in custom and _is_date_format(custom[fid])):
                    date_styles.add(i)

    ws = ET.fromstring(zf.read(path))
    rows: list[dict[int, str]] = []
    max_col = -1
    for row in ws.iter():
        if not row.tag.endswith("}row"):
            continue
        values: dict[int, str] = {}
        next_col = 0
        for c in row:
            if not c.tag.endswith("}c"):
                continue
            ref = c.get("r")
            m = _CELL_REF.match(ref) if ref else None
            col = _col_index(m.group(1)) if m else next_col
            next_col = col + 1
            kind = c.get("t", "n")
            v = c.find("{*}v")
            raw = v.text if v is not None else None
            if kind == "s" and raw is not None:
                value: str | None = shared[int(raw)]
            elif kind == "inlineStr":
                value = _text(c.find("{*}is"))
            elif kind == "b" and raw is not None:
                value = "true" if raw == "1" else "false"
            elif kind == "n" and raw is not None and int(c.get("s", "0")) in date_styles:
                value = _serial_to_iso(float(raw), date1904)
            else:
                value = raw
            if value is not None and value != "":
                values[col] = value
                max_col = max(max_col, col)
        rows.append(values)

    while rows and not rows[-1]:
        rows.pop()
    while rows and not rows[0]:
        rows.pop(0)
    if not rows:
        raise XlsxError("worksheet is empty")
    header = [rows[0].get(i, "") for i in range(max_col + 1)]
    body = [[r.get(i) for i in range(max_col + 1)] for r in rows[1:]]
    return pd.DataFrame(body, columns=header, dtype=object)


def _cell_xml(ref: str, value: Any) -> str:
    if value is None or value is pd.NaT or (isinstance(value, float) and math.isnan(value)):
        return ""
    if isinstance(value, (bool,)):
        return f'<c r="{ref}" t="b"><v>{int(value)}</v></c>'
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
        return f'<c r="{ref}"><v>{repr(float(value)) if isinstance(value, float) else int(value)}</v></c>'
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):  # numpy scalars
        return _cell_xml(ref, value.item())
    if isinstance(value, (pd.Timestamp, datetime)):
        value = pd.Timestamp(value).isoformat(sep=" ")
    text = escape(str(value))
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def write_xlsx(target: str | Any, sheets: dict[str, pd.DataFrame]) -> None:
    """Write DataFrames to an .xlsx file (one sheet each). Dates are written as ISO text."""
    names: list[str] = []
    for raw in sheets:
        name = re.sub(r"[\[\]:*?/\\]", "_", str(raw))[:31] or "Sheet"
        base, n = name, 2
        while name in names:
            name = f"{base[:28]}_{n}"
            n += 1
        names.append(name)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        overrides = "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(names) + 1)
        )
        zf.writestr("[Content_Types].xml", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            f"{overrides}</Types>"))
        zf.writestr("_rels/.rels", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>'))
        sheet_xml = "".join(f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>'
                            for i, n in enumerate(names, start=1))
        zf.writestr("xl/workbook.xml", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{sheet_xml}</sheets></workbook>"))
        rels = "".join(
            f'<Relationship Id="rId{i}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(names) + 1))
        rels += (f'<Relationship Id="rId{len(names) + 1}" '
                 'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
                 'Target="styles.xml"/>')
        zf.writestr("xl/_rels/workbook.xml.rels", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{rels}</Relationships>"))
        zf.writestr("xl/styles.xml", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            "</styleSheet>"))
        for i, (name, df) in enumerate(zip(names, sheets.values()), start=1):
            lines = []
            header = "".join(_cell_xml(f"{_col_letters(j)}1", str(c)) for j, c in enumerate(df.columns))
            lines.append(f'<row r="1">{header}</row>')
            for r, record in enumerate(df.itertuples(index=False, name=None), start=2):
                cells = "".join(_cell_xml(f"{_col_letters(j)}{r}", v) for j, v in enumerate(record))
                lines.append(f'<row r="{r}">{cells}</row>')
            zf.writestr(f"xl/worksheets/sheet{i}.xml", (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"<sheetData>{''.join(lines)}</sheetData></worksheet>"))
    data = buf.getvalue()
    if hasattr(target, "write"):
        target.write(data)
    else:
        with open(target, "wb") as fh:
            fh.write(data)
