"""Verify agent batch Excel workbook structure, text safety, and splitting."""

from io import BytesIO
from zipfile import ZipFile

from tests.regression_helpers import saved_batch
from xeval.application.report_excel import batch_excel_filename, export_batch_excel


def test_batch_excel_filename_sanitizes_and_falls_back():
    assert batch_excel_filename("20261218T095731Z-ab12") == "20261218T095731Z-ab12.xlsx"
    assert batch_excel_filename('../weird "name"/1') == "weird-name-1.xlsx"
    assert batch_excel_filename("...") == "batch-report.xlsx"
    assert batch_excel_filename("") == "batch-report.xlsx"


async def test_export_batch_excel_splits_long_outputs_and_disables_formulas(tmp_path):
    summary = await saved_batch(tmp_path, [True, False])
    first_id = summary["trials"][0]["trial_id"]
    second_id = summary["trials"][1]["trial_id"]
    long_output = "=SUM(1,2) " + ("a" * 35_000)

    content = export_batch_excel(
        summary,
        {
            first_id: (long_output, None),
            second_id: (None, "Saved final output is unavailable."),
        },
    )

    with ZipFile(BytesIO(content)) as workbook:
        sheets = workbook.read("xl/workbook.xml").decode()
        for name in ("Summary", "Tasks", "Graders", "Trials", "Grades", "Outputs"):
            assert f'name="{name}"' in sheets

        strings = workbook.read("xl/sharedStrings.xml").decode()
        assert summary["batch_id"] in strings
        assert summary["tasks"][0]["id"] in strings
        assert "Saved final output is unavailable." in strings
        assert "=SUM(1,2)" in strings

        outputs_sheet = workbook.read("xl/worksheets/sheet6.xml").decode()
        # First trial's 35,010-char output splits into Part 1 and Part 2 rows,
        # plus second trial's error row = 3 data rows + 1 header row = 4 rows.
        assert 'r="4"' in outputs_sheet
        assert "<f>" not in outputs_sheet
        assert "<f>" not in workbook.read("xl/worksheets/sheet4.xml").decode()
