"""Load inline and spreadsheet-backed model evaluation datasets."""

import csv
from pathlib import Path

import yaml
from pydantic import Field, JsonValue, ValidationError

from xeval.application.model_eval import ModelEvalDataset, ModelEvalInput
from xeval.domain.base import DisplayName, StrictModel

_REQUIRED_COLUMNS = {"id", "expected_tool"}
_METADATA_COLUMNS = _REQUIRED_COLUMNS | {"label"}


class ModelEvalCsvSource(StrictModel):
    """Describe a CSV file and its shared request variables."""

    id: DisplayName
    csv: DisplayName
    columns: dict[DisplayName, DisplayName] | None = None
    defaults: dict[str, JsonValue] = Field(default_factory=dict)


def load_model_eval_dataset(path: Path) -> ModelEvalDataset:
    """Load a YAML dataset with inline inputs or a relative CSV reference.

    Raises:
        ValueError: If the dataset or a CSV record is invalid.
        OSError: If a referenced file cannot be read.
        yaml.YAMLError: If the dataset manifest contains malformed YAML.
    """
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    if isinstance(manifest, dict) and "csv" in manifest:
        source = ModelEvalCsvSource.model_validate(manifest)
        inputs = _load_csv_inputs(path.parent / source.csv, source)
        return ModelEvalDataset(id=source.id, inputs=inputs)
    return ModelEvalDataset.model_validate(manifest)


def _load_csv_inputs(path: Path, source: ModelEvalCsvSource) -> list[ModelEvalInput]:
    """Read UTF-8 CSV records, reporting malformed records by file and line."""
    inputs: list[ModelEvalInput] = []
    input_ids: set[str] = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        try:
            columns = [column.strip() for column in next(reader, [])]
            if not columns or "" in columns:
                raise ValueError(f"{path}: CSV requires named columns")
            if len(set(columns)) != len(columns):
                raise ValueError(f"{path}: CSV column names must be unique")
            mapping = source.columns
            if mapping is None:
                mapping = {column: column for column in columns}
            missing_columns = mapping.keys() - set(columns)
            if missing_columns:
                names = ", ".join(sorted(missing_columns))
                raise ValueError(f"{path}: CSV is missing mapped columns: {names}")
            mapped_fields = set(mapping.values())
            if len(mapped_fields) != len(mapping):
                raise ValueError(f"{path}: Each CSV field must map to a unique destination")
            missing_fields = _REQUIRED_COLUMNS - mapped_fields
            if missing_fields:
                names = ", ".join(sorted(missing_fields))
                raise ValueError(f"{path}: CSV mapping is missing required fields: {names}")
            for values in reader:
                if not values:
                    continue
                location = f"{path}:{reader.line_num}"
                if len(values) != len(columns):
                    raise ValueError(f"{location}: CSV field count differs from the header")
                cells = dict(zip(columns, values, strict=True))
                row = {field: cells[column] for column, field in mapping.items()}
                variables = dict(source.defaults)
                for column, value in row.items():
                    if column not in _METADATA_COLUMNS and value != "":
                        variables[column] = value
                try:
                    case = ModelEvalInput(
                        id=row["id"],
                        label=row.get("label") or None,
                        expected_tool=row["expected_tool"],
                        variables=variables,
                    )
                except ValidationError as error:
                    fields = ", ".join(str(issue["loc"][0]) for issue in error.errors())
                    raise ValueError(f"{location}: Invalid CSV fields: {fields}") from error
                if case.id in input_ids:
                    raise ValueError(f"{location}: Duplicate CSV input ID")
                input_ids.add(case.id)
                inputs.append(case)
        except csv.Error as error:
            raise ValueError(f"{path}:{reader.line_num}: Invalid CSV syntax") from error
    if not inputs:
        raise ValueError(f"{path}: CSV must contain at least one input")
    return inputs
