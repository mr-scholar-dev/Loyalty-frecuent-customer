"""Built-in .xlsx reader/writer (no openpyxl required)."""

from __future__ import annotations

import io
import zipfile

import numpy as np
import pandas as pd
import pytest

from analytics_platform.ingestion.file_reader import FileReadError, read_bytes
from analytics_platform.ingestion.xlsx import XlsxError, read_xlsx, write_xlsx


def test_roundtrip_values():
    df = pd.DataFrame({"name": ["a", "b & <c>", None], "qty": [1, 2, 3], "x": [1.5, np.nan, -2.25],
                       "flag": [True, False, True], "when": pd.to_datetime(["2026-01-01", "2026-01-02 10:30", None], format="ISO8601")})
    buf = io.BytesIO()
    write_xlsx(buf, {"data": df, "second sheet": df.head(1)})
    back = read_xlsx(buf.getvalue())
    assert list(back.columns) == ["name", "qty", "x", "flag", "when"]
    assert back["name"].tolist() == ["a", "b & <c>", None]
    assert back["qty"].tolist() == ["1", "2", "3"]
    assert back["x"].tolist() == ["1.5", None, "-2.25"]
    assert back["flag"].tolist() == ["true", "false", "true"]
    assert back["when"].tolist() == ["2026-01-01 00:00:00", "2026-01-02 10:30:00", None]
    assert len(read_xlsx(buf.getvalue(), "second sheet")) == 1
    assert len(read_xlsx(buf.getvalue(), 1)) == 1


def _workbook(sheet_xml: str, shared: str = "", styles: str = "", date1904: bool = False) -> bytes:
    """Hand-built workbook mimicking Excel's own output (shared strings, styles, dates)."""
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        pr = '<workbookPr date1904="1"/>' if date1904 else ""
        zf.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
                    f'2006/relationships">{pr}<sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels",
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="x" Target="/xl/worksheets/sheet1.xml"/></Relationships>')
        zf.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{sheet_xml}</sheetData></worksheet>")
        if shared:
            zf.writestr("xl/sharedStrings.xml", f"<sst {ns}>{shared}</sst>")
        if styles:
            zf.writestr("xl/styles.xml", f"<styleSheet {ns}>{styles}</styleSheet>")
    return buf.getvalue()


def test_excel_style_workbook():
    shared = "<si><t>Lot</t></si><si><t>Date</t></si><si><r><t>L</t></r><r><t>100</t></r></si><si><t>Temp</t></si>"
    styles = ('<numFmts><numFmt numFmtId="164" formatCode="dd/mm/yyyy;@"/></numFmts>'
              '<cellXfs><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="22"/><xf numFmtId="2"/></cellXfs>')
    sheet = ('<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="D1" t="s"><v>3</v></c></row>'
             '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" s="1"><v>46023</v></c><c r="D2" s="3"><v>21.5</v></c></row>'
             '<row r="3"><c r="A3" t="str"><v>L101</v></c><c r="B3" s="2"><v>46023.75</v></c>'
             '<c r="D3" t="e"><v>#N/A</v></c></row>'
             '<row r="5"/>')
    df = read_xlsx(_workbook(sheet, shared, styles))
    assert list(df.columns) == ["Lot", "Date", "", "Temp"]  # gap column kept, named later by standardisation
    assert df["Lot"].tolist() == ["L100", "L101"]
    assert df["Date"].tolist() == ["2026-01-01", "2026-01-01 18:00:00"]
    assert df["Temp"].tolist() == ["21.5", "#N/A"]  # error codes kept raw -> quarantined as invalid numbers


def test_date1904_system():
    styles = '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs>'
    sheet = '<row r="1"><c r="A1" t="inlineStr"><is><t>d</t></is></c></row><row r="2"><c r="A2" s="1"><v>0</v></c></row>'
    assert read_xlsx(_workbook(sheet, styles=styles, date1904=True))["d"].tolist() == ["1904-01-01"]


def test_matches_openpyxl_when_available():
    openpyxl = pytest.importorskip("openpyxl")
    from datetime import datetime
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["id", "value", "when", "ok"])
    ws.append(["A", 1.25, datetime(2026, 3, 4), True])
    ws.append(["B", None, datetime(2026, 3, 5, 8, 15), False])
    buf = io.BytesIO()
    wb.save(buf)
    df = read_xlsx(buf.getvalue())
    assert df.to_dict("list") == {"id": ["A", "B"], "value": ["1.25", None],
                                  "when": ["2026-03-04", "2026-03-05 08:15:00"], "ok": ["true", "false"]}


def test_written_file_opens_in_openpyxl():
    openpyxl = pytest.importorskip("openpyxl")
    buf = io.BytesIO()
    write_xlsx(buf, {"s": pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})})
    ws = openpyxl.load_workbook(io.BytesIO(buf.getvalue())).active
    assert [[c.value for c in row] for row in ws.iter_rows()] == [["a", "b"], [1, "x"], [2, "y"]]


def test_invalid_workbooks():
    with pytest.raises(XlsxError):
        read_xlsx(b"not a zip")
    with pytest.raises(FileReadError):
        read_bytes(b"not a zip", "x.xlsx")
    styles = ""
    with pytest.raises(XlsxError, match="empty"):
        read_xlsx(_workbook("", styles=styles))
