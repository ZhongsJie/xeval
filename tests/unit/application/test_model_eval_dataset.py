"""Verify spreadsheet-backed datasets preserve model request variables."""

from pathlib import Path

import pytest

from xeval.application.model_eval_dataset import load_model_eval_dataset


def test_csv_dataset_loads_relative_file_with_typed_defaults(tmp_path: Path) -> None:
    manifest = tmp_path / "dataset.yaml"
    manifest.write_text(
        "id: cases\ncsv: cases.csv\ndefaults:\n  model: shared\n  temperature: 0.0\n",
        encoding="utf-8",
    )
    (tmp_path / "cases.csv").write_text(
        'id,label,expected_tool,prompt,model\na,,weather,"上海,\n天气",\nb,北京,weather,001,other\n',
        encoding="utf-8-sig",
    )
    first, second = load_model_eval_dataset(manifest).inputs
    assert first.label is None
    assert first.variables == {"model": "shared", "temperature": 0.0, "prompt": "上海,\n天气"}
    assert second.variables == {"model": "other", "temperature": 0.0, "prompt": "001"}


@pytest.mark.parametrize(
    ("records", "message"),
    [
        ("a,weather\na,weather\n", "Duplicate CSV input ID"),
        ("a,weather,extra\n", "CSV field count differs"),
        ("a,\n", "Invalid CSV fields: expected_tool"),
    ],
)
def test_csv_dataset_reports_bad_record(tmp_path: Path, records: str, message: str) -> None:
    manifest = tmp_path / "dataset.yaml"
    manifest.write_text("id: cases\ncsv: cases.csv\n", encoding="utf-8")
    (tmp_path / "cases.csv").write_text("id,expected_tool\n" + records, encoding="utf-8")
    with pytest.raises(ValueError, match=rf"cases\.csv:[23]: {message}"):
        load_model_eval_dataset(manifest)


def test_flat_mapping_reads_only_declared_csv_columns(tmp_path: Path) -> None:
    manifest = tmp_path / "dataset.yaml"
    manifest.write_text(
        "id: cases\ncsv: cases.csv\ncolumns:\n"
        "  案例编号: id\n  用户问题: prompt\n  预期工具: expected_tool\n",
        encoding="utf-8",
    )
    (tmp_path / "cases.csv").write_text(
        "案例编号,用户问题,预期工具,备注\na,上海天气,weather,internal\n",
        encoding="utf-8",
    )
    (case,) = load_model_eval_dataset(manifest).inputs
    assert (case.id, case.expected_tool, case.variables) == (
        "a",
        "weather",
        {"prompt": "上海天气"},
    )


@pytest.mark.parametrize(
    ("mapping", "message"),
    [
        ("{key: id, absent: expected_tool}", "missing mapped columns: absent"),
        ("{key: id, tool: id}", "unique destination"),
        ("{key: id, tool: prompt}", "missing required fields: expected_tool"),
    ],
)
def test_flat_mapping_rejects_invalid_declarations(
    tmp_path: Path, mapping: str, message: str
) -> None:
    manifest = tmp_path / "dataset.yaml"
    manifest.write_text(
        f"id: cases\ncsv: cases.csv\ncolumns: {mapping}\n",
        encoding="utf-8",
    )
    (tmp_path / "cases.csv").write_text("key,tool\na,weather\n", encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        load_model_eval_dataset(manifest)
