import asyncio
import threading
from decimal import Decimal
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi import HTTPException, UploadFile

from app.models.do.budget_distributor import BudgetDistributorDO
from app.services import workbench_service
from app.services.workbench_service import SPREADSHEET_NAMESPACE, WorkbenchService


def _xlsx_with_rows(rows: list[list[str]]) -> bytes:
    xml_rows: list[str] = []
    for row_number, values in enumerate(rows, start=1):
        cells: list[str] = []
        for column_index, value in enumerate(values):
            column_name = chr(ord("A") + column_index)
            cells.append(
                f'<c r="{column_name}{row_number}" t="inlineStr"><is><t>{value}</t></is></c>'
            )
        xml_rows.append(f'<row r="{row_number}">{"".join(cells)}</row>')
    worksheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(xml_rows)}</sheetData></worksheet>'
    )
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", worksheet)
    return output.getvalue()


def test_import_parser_accepts_template_headers() -> None:
    content = _xlsx_with_rows(
        [
            ["distributor_code", "allocate_amount", "desc"],
            ["D001", "1250.50", "首轮分配"],
        ]
    )
    upload = UploadFile(filename="allocation.xlsx", file=BytesIO(content))

    rows = asyncio.run(WorkbenchService._parse_import_file(upload, 1024 * 1024))

    assert len(rows) == 1
    assert rows[0].distributor_code == "D001"
    assert rows[0].distributor_budget_amount == Decimal("1250.50")
    assert rows[0].description == "首轮分配"


def test_import_parser_rejects_duplicate_distributor_codes() -> None:
    content = _xlsx_with_rows(
        [
            ["经销商编码", "分配金额", "说明"],
            ["D001", "100", "第一行"],
            ["D001", "200", "重复行"],
        ]
    )
    upload = UploadFile(filename="allocation.xlsx", file=BytesIO(content))

    with pytest.raises(HTTPException, match="经销商编码重复"):
        asyncio.run(WorkbenchService._parse_import_file(upload, 1024 * 1024))


def test_import_parser_does_not_block_other_async_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    release = threading.Event()

    def slow_workbook_parse(_content: bytes) -> list[tuple[object, ...]]:
        started.set()
        release.wait(timeout=2)
        return [
            ("distributor_code", "allocate_amount", "desc"),
            ("D001", "100", "test"),
        ]

    monkeypatch.setattr(WorkbenchService, "_read_xlsx_rows", slow_workbook_parse)
    upload = UploadFile(filename="allocation.xlsx", file=BytesIO(b"xlsx-data"))

    async def run() -> None:
        task = asyncio.create_task(WorkbenchService._parse_import_file(upload, 1024))
        try:
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(0.005)
            assert started.is_set()
            await asyncio.sleep(0.01)
            assert not task.done()
        finally:
            release.set()
        assert (await task)[0].distributor_code == "D001"

    asyncio.run(run())


def test_allocation_rate_uses_initiative_plan_budget() -> None:
    allocation = BudgetDistributorDO(
        id=1,
        planning_year=2027,
        sector="PCMO",
        department="MKT",
        resource_type="Trade",
        initiative_name="Initiative A",
        distributor_code="D001",
        distributor_budget_amount=Decimal("25.00"),
        input_source="MANUAL",
        description=None,
    )

    result = WorkbenchService._allocation_vo(allocation, Decimal("100.00"))

    assert result.rate == Decimal("0.2500")


def _parts(sheet: str, shared: str = "<sst/>") -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
        archive.writestr("xl/sharedStrings.xml", shared)
    return output.getvalue()


def _sheet(cell: str) -> str:
    ns = SPREADSHEET_NAMESPACE[1:-1]
    return f'<worksheet xmlns="{ns}"><sheetData><row>{cell}</row></sheetData></worksheet>'


def test_shared_string_and_inline_values() -> None:
    shared = f'<sst xmlns="{SPREADSHEET_NAMESPACE[1:-1]}"><si><t>Name</t></si></sst>'
    sheet = _sheet('<c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>B</t></is></c>')
    assert WorkbenchService._read_xlsx_rows(_parts(sheet, shared)) == [("Name", "B")]


@pytest.mark.parametrize(
    ("limit", "value"),
    [
        ("MAX_XLSX_MEMBERS", 1),
        ("MAX_XLSX_EXPANDED_BYTES", 10),
        ("MAX_XLSX_XML_BYTES", 32),
        ("MAX_XLSX_DEPTH", 2),
        ("MAX_XLSX_XML_ELEMENTS", 3),
        ("MAX_XLSX_VALUE_SLOTS", 2),
    ],
)
def test_rejects_workbook_exceeding_resource_limits(monkeypatch, limit, value):
    monkeypatch.setattr(workbench_service, limit, value)
    content = _parts(_sheet('<c r="C1"><v>1</v></c>'))
    with pytest.raises(ValueError):
        WorkbenchService._read_xlsx_rows(content)
    with pytest.raises(HTTPException) as caught:
        WorkbenchService._parse_import_content(content)
    assert caught.value.status_code == 400


@pytest.mark.parametrize(
    ("sheet", "shared"),
    [
        ("<!DOCTYPE worksheet><worksheet/>", "<sst/>"),
        ("<worksheet/>", "<!DOCTYPE sst><sst/>"),
        (_sheet('<c r="XFE1"><v>1</v></c>'), "<sst/>"),
        (_sheet('<c r="A1" t="s"><v>-1</v></c>'), "<sst/>"),
        (_sheet('<c r="A1" t="s"><v>1</v></c>'), "<sst/>"),
        ("<worksheet/>", "<sst>"),
    ],
)
def test_rejects_invalid_xlsx_parts(sheet, shared):
    with pytest.raises(HTTPException) as caught:
        WorkbenchService._parse_import_content(_parts(sheet, shared))
    assert caught.value.status_code == 400
    assert "xlsx" in caught.value.detail
