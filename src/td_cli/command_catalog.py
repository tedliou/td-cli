"""Command definitions and input validation for Protocol v4."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PureWindowsPath
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from td_cli.operator_catalog import OPERATOR_CATALOG


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def _valid_operator_path(value: str) -> str:
    if (
        not value.startswith("/")
        or value != "/"
        and any(part in {"", ".", ".."} for part in value.split("/")[1:])
        or any(character in value for character in "*?[]")
    ):
        if re.match(r"^[A-Za-z]:[/\\]", value):
            # Git Bash (MSYS) rewrites a leading "/project1" into "C:/Program Files/Git/project1".
            raise ValueError(
                "operator_path must be canonical and absolute, not a Windows path "
                "(in Git Bash, set MSYS_NO_PATHCONV=1 to stop path conversion)"
            )
        raise ValueError("operator_path must be canonical and absolute")
    return value


class OperatorInput(StrictModel):
    operator_path: str

    _operator_path = field_validator("operator_path")(_valid_operator_path)


class ChildrenInput(OperatorInput):
    op_type: str | None = None


class CustomParameterDefinition(StrictModel):
    name: str = Field(pattern=r"^[A-Z][a-z0-9]{0,31}$")
    label: str = Field(min_length=1, max_length=128)


class CustomFloatDefinition(CustomParameterDefinition):
    kind: Literal["float"]
    default: float = Field(allow_inf_nan=False)
    minimum: float = Field(allow_inf_nan=False)
    maximum: float = Field(allow_inf_nan=False)

    @field_validator("default", "minimum", "maximum", mode="before")
    @classmethod
    def reject_boolean(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("numeric controls do not accept booleans")  # noqa: TRY004 - Pydantic validator
        return value

    @model_validator(mode="after")
    def valid_range(self) -> CustomFloatDefinition:
        if not self.minimum <= self.default <= self.maximum or self.minimum >= self.maximum:
            raise ValueError("default must be inside an increasing range")
        return self


class CustomToggleDefinition(CustomParameterDefinition):
    kind: Literal["toggle"]
    default: bool


MAX_MENU_ITEMS = 256
MAX_MENU_ITEM_CHARACTERS = 128
# Results echo names and labels once; this ASCII-escaped bound keeps them well inside an outcome.
MAX_MENU_JSON_BYTES = 65_536


def _valid_menu_items(names: list[str], labels: list[str]) -> None:
    if len(names) != len(labels):
        raise ValueError("menu names and labels must have the same number of items")
    if len(set(names)) != len(names):
        raise ValueError("menu names must be unique")
    if any(not item for item in names + labels):
        raise ValueError("menu names and labels must not be empty")
    if any(len(item) > MAX_MENU_ITEM_CHARACTERS for item in names + labels):
        raise ValueError(
            f"menu names and labels must be at most {MAX_MENU_ITEM_CHARACTERS} characters"
        )
    if len(json.dumps(names + labels, ensure_ascii=True)) > MAX_MENU_JSON_BYTES:
        raise ValueError(f"menu names and labels exceed the {MAX_MENU_JSON_BYTES}-byte JSON budget")


class CustomMenuDefinition(CustomParameterDefinition):
    kind: Literal["menu"]
    default: str
    menu_names: list[str] = Field(min_length=1, max_length=MAX_MENU_ITEMS)
    menu_labels: list[str] = Field(min_length=1, max_length=MAX_MENU_ITEMS)

    @model_validator(mode="after")
    def valid_menu(self) -> CustomMenuDefinition:
        _valid_menu_items(self.menu_names, self.menu_labels)
        if self.default not in self.menu_names:
            raise ValueError("menu default must name one of the menu names")
        return self


class CreateParameterPageInput(OperatorInput):
    page: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9 ]*$")
    parameters: list[
        Annotated[
            CustomFloatDefinition | CustomToggleDefinition | CustomMenuDefinition,
            Field(discriminator="kind"),
        ]
    ] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def unique_names(self) -> CreateParameterPageInput:
        if len({item.name for item in self.parameters}) != len(self.parameters):
            raise ValueError("parameter names must be unique")
        size = len(json.dumps(self.model_dump(), ensure_ascii=True).encode("ascii"))
        size += len(json.dumps(self.operator_path, ensure_ascii=True)) * len(self.parameters)
        if size > 16384:
            raise ValueError("parameter page definition exceeds the 16384-byte JSON budget")
        return self


class ConnectionsInput(OperatorInput):
    max_connections: int = Field(default=256, ge=1, le=1000)


MAX_INSPECTION_ITEMS = 100
MAX_INSPECTION_STRING_BYTES = 4096
MAX_TOX_FILE_BYTES = 67_108_864
MAX_FULL_INVENTORY_OPERATORS = 1000
MAX_SUMMARY_INVENTORY_OPERATORS = 10_000


class InspectOperatorInput(OperatorInput):
    max_items: int = Field(default=MAX_INSPECTION_ITEMS, ge=1, le=1000)


class OperatorColorInput(StrictModel):
    red: float = Field(ge=0, le=1, allow_inf_nan=False)
    green: float = Field(ge=0, le=1, allow_inf_nan=False)
    blue: float = Field(ge=0, le=1, allow_inf_nan=False)


OPERATOR_STATE_FIELDS = (
    "node_x",
    "node_y",
    "node_width",
    "node_height",
    "color",
    "comment",
    "bypass",
    "viewer",
    "expose",
    "lock",
    "display",
    "render",
)
OPERATOR_STATE_BOOLEAN_FIELDS = ("bypass", "viewer", "expose", "lock", "display", "render")
MAX_DAT_CONTENT_BYTES = 32_768
MAX_TABLE_ROWS = 256
MAX_TABLE_COLUMNS = 256
MAX_TABLE_CELLS = 4096
MAX_TABLE_CELL_BYTES = 16_384


class SetOperatorStateInput(OperatorInput):
    node_x: int | None = Field(default=None, ge=-32768, le=32767)
    node_y: int | None = Field(default=None, ge=-32768, le=32767)
    node_width: int | None = Field(default=None, ge=1, le=32767)
    node_height: int | None = Field(default=None, ge=1, le=32767)
    color: OperatorColorInput | None = None
    comment: str | None = Field(default=None, max_length=4096)
    bypass: bool | None = None
    viewer: bool | None = None
    expose: bool | None = None
    lock: bool | None = None
    display: bool | None = None
    render: bool | None = None

    @model_validator(mode="after")
    def patch_is_not_empty(self) -> SetOperatorStateInput:
        if all(getattr(self, field) is None for field in OPERATOR_STATE_FIELDS):
            raise ValueError("at least one Operator state field is required")
        return self


class TextDatReadInput(OperatorInput):
    max_bytes: int = Field(default=MAX_DAT_CONTENT_BYTES, ge=1, le=MAX_DAT_CONTENT_BYTES)
    offset: int | None = Field(
        default=None,
        ge=0,
        exclude_if=lambda value: value is None,
        description="UTF-8 byte offset; read one chunk of at most max_bytes and its next_offset.",
    )


MAX_CHOP_VALUES = 4096


class ChopValuesInput(OperatorInput):
    channels: list[Annotated[str, Field(min_length=1, max_length=256)]] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CHOP_VALUES,
        exclude_if=lambda value: value is None,
        description="Read only these channel names.",
    )
    sample_offset: int | None = Field(
        default=None,
        ge=0,
        exclude_if=lambda value: value is None,
        description="First sample index; with sample_count reads a range instead of current values.",
    )
    sample_count: int | None = Field(
        default=None, ge=1, le=MAX_CHOP_VALUES, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def range_is_complete(self) -> ChopValuesInput:
        if (self.sample_offset is None) != (self.sample_count is None):
            raise ValueError("sample_offset and sample_count must be given together")
        return self


class TextDatSetInput(OperatorInput):
    text: str

    @field_validator("text")
    @classmethod
    def text_fits_content_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > MAX_DAT_CONTENT_BYTES:
            raise ValueError("text exceeds the UTF-8 content limit")
        return value


class TableDatReadInput(OperatorInput):
    row_offset: int = Field(default=0, ge=0, le=MAX_TABLE_ROWS - 1)
    column_offset: int = Field(default=0, ge=0, le=MAX_TABLE_COLUMNS - 1)
    row_count: int = Field(default=64, ge=1, le=MAX_TABLE_ROWS)
    column_count: int = Field(default=64, ge=1, le=MAX_TABLE_COLUMNS)
    max_bytes: int = Field(default=MAX_DAT_CONTENT_BYTES, ge=1, le=MAX_DAT_CONTENT_BYTES)

    @model_validator(mode="after")
    def window_fits_cell_limit(self) -> TableDatReadInput:
        if self.row_count * self.column_count > MAX_TABLE_CELLS:
            raise ValueError("table window exceeds the cell limit")
        return self


def _validate_table_rows(rows: list[list[str]], *, allow_empty: bool) -> list[list[str]]:
    if not rows:
        if allow_empty:
            return rows
        raise ValueError("table patch must contain at least one row")
    column_count = len(rows[0])
    if column_count == 0:
        raise ValueError("table rows must contain at least one cell")
    if len(rows) > MAX_TABLE_ROWS or column_count > MAX_TABLE_COLUMNS:
        raise ValueError("table dimensions exceed the limit")
    if len(rows) * column_count > MAX_TABLE_CELLS:
        raise ValueError("table content exceeds the cell limit")
    total_bytes = 0
    for row in rows:
        if len(row) != column_count:
            raise ValueError("table rows must be rectangular")
        for cell in row:
            cell_bytes = len(cell.encode("utf-8"))
            if cell_bytes > MAX_TABLE_CELL_BYTES:
                raise ValueError("table cell exceeds the UTF-8 byte limit")
            total_bytes += cell_bytes
    if total_bytes > MAX_DAT_CONTENT_BYTES:
        raise ValueError("table content exceeds the UTF-8 byte limit")
    return rows


class TableDatReplaceInput(OperatorInput):
    rows: list[list[str]]

    @field_validator("rows")
    @classmethod
    def rows_are_bounded_and_rectangular(cls, value: list[list[str]]) -> list[list[str]]:
        return _validate_table_rows(value, allow_empty=True)


class TableDatPatchInput(OperatorInput):
    row_offset: int = Field(default=0, ge=0, le=MAX_TABLE_ROWS - 1)
    column_offset: int = Field(default=0, ge=0, le=MAX_TABLE_COLUMNS - 1)
    rows: list[list[str]]

    @field_validator("rows")
    @classmethod
    def rows_are_bounded_and_rectangular(cls, value: list[list[str]]) -> list[list[str]]:
        return _validate_table_rows(value, allow_empty=False)

    @model_validator(mode="after")
    def patch_bounds_fit_protocol_dimensions(self) -> TableDatPatchInput:
        if (
            self.row_offset + len(self.rows) > MAX_TABLE_ROWS
            or self.column_offset + len(self.rows[0]) > MAX_TABLE_COLUMNS
        ):
            raise ValueError("table patch exceeds the dimension limit")
        return self


class CreateOperatorInput(StrictModel):
    parent_path: str
    op_type: str
    name: str
    node_x: int = Field(default=0, ge=-32768, le=32767)
    node_y: int = Field(default=0, ge=-32768, le=32767)
    allow_conditional: bool = False

    _parent_path = field_validator("parent_path")(_valid_operator_path)

    @field_validator("name")
    @classmethod
    def name_is_safe_and_exact(cls, value: str) -> str:
        return _valid_operator_name(value)

    @model_validator(mode="after")
    def operator_type_is_in_locked_catalog(self) -> CreateOperatorInput:
        OPERATOR_CATALOG.require_creatable(self.op_type, allow_conditional=self.allow_conditional)
        return self


def _valid_operator_name(value: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value) is None:
        raise ValueError("name must be a safe exact Operator name")
    return value


class RenameOperatorInput(OperatorInput):
    new_name: str

    _new_name = field_validator("new_name")(_valid_operator_name)


class InventoryModeInput(StrictModel):
    max_operators: int = Field(default=256, ge=1, le=MAX_SUMMARY_INVENTORY_OPERATORS)
    # Defaults are omitted from the wire so a newer CLI still talks to an older Daemon.
    inventory: Literal["full", "summary"] = Field(
        default="full",
        exclude_if=lambda value: value == "full",
        description="summary: report a digest and type counts instead of every Operator.",
    )

    @model_validator(mode="after")
    def full_inventory_fits_one_outcome(self) -> Self:
        if self.inventory == "full" and self.max_operators > MAX_FULL_INVENTORY_OPERATORS:
            raise ValueError(
                f"max_operators above {MAX_FULL_INVENTORY_OPERATORS} requires inventory 'summary'"
            )
        return self


class DestroyOperatorInput(OperatorInput, InventoryModeInput):
    recursive: bool = Field(
        default=False, description="Also destroy a non-empty COMP and its whole subtree."
    )
    allow_connected: bool = Field(
        default=False,
        description="Destroy even when wired; the result lists the removed detached_connections.",
    )


class StructuralDestinationInput(InventoryModeInput):
    source_path: str
    target_parent_path: str
    new_name: str
    node_x: int | None = Field(default=None, ge=-32768, le=32767)
    node_y: int | None = Field(default=None, ge=-32768, le=32767)

    _source_path = field_validator("source_path")(_valid_operator_path)
    _target_parent_path = field_validator("target_parent_path")(_valid_operator_path)
    _new_name = field_validator("new_name")(_valid_operator_name)


class CopyOperatorInput(StructuralDestinationInput):
    include_docked: bool = False


class MoveOperatorInput(StructuralDestinationInput):
    allow_connected: bool = Field(
        default=False,
        description="Move even when wired across the boundary; the result lists detached_connections.",
    )


def _valid_local_windows_path(value: str) -> str:
    if len(value.encode("utf-8")) > MAX_INSPECTION_STRING_BYTES:
        raise ValueError("path exceeds the UTF-8 byte limit")
    path = PureWindowsPath(value)
    if not path.is_absolute() or not path.drive or str(path).startswith("\\\\"):
        raise ValueError("path must be an absolute local Windows path")
    if any(part in {"", ".", ".."} for part in path.parts[1:]):
        raise ValueError("path must be canonical")
    if ":" in str(path)[2:]:
        raise ValueError("alternate data streams are not supported")
    return value


class ImportToxInput(InventoryModeInput):
    parent_path: str
    tox_path: str
    allowlist_root: str
    target_name: str
    trusted: Literal[True]
    replace: bool = False
    max_file_bytes: int = Field(default=MAX_TOX_FILE_BYTES, ge=1, le=MAX_TOX_FILE_BYTES)
    root_child: str | None = Field(default=None, exclude_if=lambda value: value is None)

    _parent_path = field_validator("parent_path")(_valid_operator_path)
    _tox_path = field_validator("tox_path")(_valid_local_windows_path)
    _allowlist_root = field_validator("allowlist_root")(_valid_local_windows_path)
    _target_name = field_validator("target_name")(_valid_operator_name)

    @field_validator("tox_path")
    @classmethod
    def tox_path_has_exact_extension(cls, value: str) -> str:
        if PureWindowsPath(value).suffix.lower() != ".tox":
            raise ValueError("tox_path must have a .tox extension")
        return value

    @field_validator("root_child")
    @classmethod
    def root_child_is_an_operator_name(cls, value: str | None) -> str | None:
        return None if value is None else _valid_operator_name(value)


class ConnectOperatorsInput(StrictModel):
    source_path: str
    target_path: str
    output_index: int = Field(default=0, ge=0, le=255)
    input_index: int = Field(default=0, ge=0, le=255)
    replace: bool = False

    _source_path = field_validator("source_path")(_valid_operator_path)
    _target_path = field_validator("target_path")(_valid_operator_path)


class DisconnectOperatorsInput(StrictModel):
    source_path: str
    target_path: str
    output_index: int = Field(default=0, ge=0, le=255)
    input_index: int = Field(default=0, ge=0, le=255)

    _source_path = field_validator("source_path")(_valid_operator_path)
    _target_path = field_validator("target_path")(_valid_operator_path)


class ParameterInput(OperatorInput):
    parameter: str

    @field_validator("parameter")
    @classmethod
    def parameter_is_not_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("parameter must not be empty")
        return value


MAX_LISTED_PARAMETER_NAMES = 256


class ParameterListInput(OperatorInput):
    names: list[Annotated[str, Field(min_length=1, max_length=256)]] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_LISTED_PARAMETER_NAMES,
        exclude_if=lambda value: value is None,
        description="List only these parameters, by exact name.",
    )
    include_values: bool = Field(
        default=False,
        exclude_if=lambda value: value is False,
        description="Attach each parameter's current value in the parameters.get shape.",
    )
    non_default_only: bool = Field(
        default=False,
        exclude_if=lambda value: value is False,
        description="List only parameters that differ from their defaults; implies values.",
    )
    include_menu_options: bool = Field(
        default=True,
        exclude_if=lambda value: value is True,
        description="Include menu_names and menu_labels; false reports them as null.",
    )


MAX_PARAMETER_SOURCE_BYTES = 16_384
MAX_MULTI_OP_PATHS = 256
MAX_SEQUENCE_BLOCKS = 128
MAX_SEQUENCE_PARAMETERS = 256

ParameterValue = bool | int | float | str | None | list[str]


class ParameterSourceInput(StrictModel):
    kind: Literal["export_channel", "bind_parameter"]
    operator_path: str
    channel: str | None = Field(default=None, min_length=1, max_length=256)
    parameter: str | None = Field(default=None, min_length=1, max_length=256)

    _operator_path = field_validator("operator_path")(_valid_operator_path)

    @field_validator("parameter")
    @classmethod
    def parameter_is_runtime_identifier(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", value) is None:
            raise ValueError("parameter must be a TouchDesigner runtime identifier")
        return value

    @model_validator(mode="after")
    def identity_matches_kind(self) -> ParameterSourceInput:
        if self.kind == "export_channel" and (self.channel is None or self.parameter is not None):
            raise ValueError("export_channel requires only channel")
        if self.kind == "bind_parameter" and (self.parameter is None or self.channel is not None):
            raise ValueError("bind_parameter requires only parameter")
        return self


class SetParameterInput(ParameterInput):
    mode: Literal["constant", "expression", "export", "bind"]
    value: ParameterValue = None
    source: ParameterSourceInput | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def value_matches_protocol_limits(self) -> SetParameterInput:
        value = self.value
        if type(value) is int and abs(value) > 9_007_199_254_740_991:
            raise ValueError("integer is outside the JavaScript safe-integer range")
        if type(value) is float and not math.isfinite(value):
            raise ValueError("number must be finite")
        if isinstance(value, list) and len(value) > MAX_MULTI_OP_PATHS:
            raise ValueError("too many Operator paths")
        if isinstance(value, list):
            for path in value:
                _valid_operator_path(path)
        if self.mode == "expression" and type(value) is not str:
            raise ValueError("expression value must be source text")
        if isinstance(value, str) and len(value.encode("utf-8")) > MAX_PARAMETER_SOURCE_BYTES:
            raise ValueError("expression source is too large")
        if self.mode in {"export", "bind"}:
            expected = "export_channel" if self.mode == "export" else "bind_parameter"
            if self.source is None or self.source.kind != expected or value is not None:
                raise ValueError(f"{self.mode} requires a matching typed source")
        elif self.source is not None:
            raise ValueError("constant and expression modes do not accept source")
        return self


class SetMenuOptionsInput(ParameterInput):
    menu_names: list[str] = Field(min_length=1, max_length=MAX_MENU_ITEMS)
    menu_labels: list[str] = Field(min_length=1, max_length=MAX_MENU_ITEMS)
    preserve: Literal["index", "name"]

    @model_validator(mode="after")
    def valid_menu(self) -> SetMenuOptionsInput:
        _valid_menu_items(self.menu_names, self.menu_labels)
        return self


class SequenceInput(OperatorInput):
    sequence: str = Field(min_length=1, max_length=256)
    max_blocks: int = Field(default=MAX_SEQUENCE_BLOCKS, ge=1, le=MAX_SEQUENCE_BLOCKS)
    max_parameters: int = Field(default=MAX_SEQUENCE_PARAMETERS, ge=1, le=MAX_SEQUENCE_PARAMETERS)


class SequenceParameterWrite(StrictModel):
    parameter: str = Field(min_length=1, max_length=256)
    mode: Literal["constant", "expression", "export", "bind"]
    value: ParameterValue = None
    source: ParameterSourceInput | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def value_matches_protocol_limits(self) -> SequenceParameterWrite:
        validated = SetParameterInput.model_validate(
            {
                "operator_path": "/",
                "parameter": self.parameter,
                "mode": self.mode,
                "value": self.value,
                "source": self.source,
            }
        )
        self.value = validated.value
        self.source = validated.source
        return self


class SequenceBlockWrite(StrictModel):
    name: str | None = Field(default=None, max_length=256)
    parameters: list[SequenceParameterWrite] = Field(max_length=MAX_SEQUENCE_PARAMETERS)


class ReplaceSequenceInput(SequenceInput):
    blocks: list[SequenceBlockWrite] = Field(max_length=MAX_SEQUENCE_BLOCKS)


class SnapshotInput(OperatorInput):
    max_depth: int = Field(default=4, ge=0, le=8)
    max_operators: int = Field(default=256, ge=1, le=1000)
    paginate: bool = Field(
        default=False,
        exclude_if=lambda value: value is False,
        description="Return one page of max_operators with next_cursor instead of failing.",
    )
    cursor: str | None = Field(
        default=None,
        min_length=1,
        max_length=4096,
        exclude_if=lambda value: value is None,
        description="next_cursor of the previous page; same root and max_depth.",
    )
    include_connections: bool = Field(
        default=False,
        exclude_if=lambda value: value is False,
        description="Attach each Operator's output connections.",
    )


class ProjectMetadataInput(StrictModel):
    pass


class ProjectSaveInput(StrictModel):
    expected_path: str
    expected_sha256: str = Field(
        pattern=r"^[0-9a-fA-F]{64}$", description="SHA-256 hex of the current .toe on disk."
    )

    @field_validator("expected_sha256", mode="before")
    @classmethod
    def lowercase_digest(cls, value: Any) -> Any:
        # PowerShell Get-FileHash prints uppercase hex; the digest itself is case-insensitive.
        return value.lower() if isinstance(value, str) else value

    @field_validator("expected_path")
    @classmethod
    def current_local_toe(cls, value: str) -> str:
        _valid_local_windows_path(value)
        if PureWindowsPath(value).suffix.lower() != ".toe":
            raise ValueError("expected_path must name a .toe file")
        return value


class BinaryExportInput(OperatorInput):
    format: Literal["tox", "png"]
    max_bytes: int = Field(default=194_560, ge=1, le=194_560)


# The same UTF-8 budget as Text DAT content; a dispatch of this size is well inside the proven
# SocketIO DAT envelope.
MAX_PYTHON_SOURCE_BYTES = 32_768


class PythonExecuteInput(StrictModel):
    source: str = Field(
        min_length=1,
        description=(
            "Python source run on the TouchDesigner main thread with the Textport globals; "
            "the value of a final expression statement is returned."
        ),
    )

    @field_validator("source")
    @classmethod
    def source_fits_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > MAX_PYTHON_SOURCE_BYTES:
            raise ValueError(f"source exceeds the {MAX_PYTHON_SOURCE_BYTES}-byte UTF-8 limit")
        return value


class EventsReadInput(StrictModel):
    after: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=200)
    include_errors: bool = True


class BatchItem(StrictModel):
    name: str
    input: dict[str, Any]

    @model_validator(mode="after")
    def validate_input(self) -> BatchItem:
        self.input = COMMAND_CATALOG.validate_input(self.name, self.input, batch=True)
        return self


BATCH_MAX_COMMANDS = 16


class BatchExecuteInput(StrictModel):
    commands: list[BatchItem] = Field(min_length=1, max_length=BATCH_MAX_COMMANDS)


# A Frame Batch runs in one dispatch callback (docs/adr/0005-frame-batch-instead-of-session.md).
FRAME_BATCH_MAX_COMMANDS = 256
# The locked SocketIO DAT is proven to deliver a dispatch of about 65 KB; larger is unmeasured.
FRAME_BATCH_MAX_BYTES = 65_536


class FrameBatchItem(StrictModel):
    name: str
    input: dict[str, Any]

    @model_validator(mode="after")
    def validate_input(self) -> FrameBatchItem:
        self.input = COMMAND_CATALOG.validate_input(self.name, self.input, frame_batch=True)
        return self


class PlanExecuteInput(StrictModel):
    commands: list[FrameBatchItem] = Field(min_length=1, max_length=FRAME_BATCH_MAX_COMMANDS)

    @model_validator(mode="after")
    def fits_one_dispatch(self) -> PlanExecuteInput:
        if frame_batch_bytes([item.model_dump(mode="json") for item in self.commands]) > (
            FRAME_BATCH_MAX_BYTES
        ):
            raise ValueError(f"commands must not exceed {FRAME_BATCH_MAX_BYTES} bytes")
        return self


def frame_batch_bytes(commands: list[dict[str, Any]]) -> int:
    """Size of the Commands as the dispatch carries them: compact, ASCII-escaped JSON.

    Only the Command list counts, as in the `parameters.menu.set` case proven in TouchDesigner,
    whose dispatch also carried its envelope on top.
    """
    return len(json.dumps(commands, separators=(",", ":")))


def _identity_result(result: dict[str, Any]) -> dict[str, Any]:
    return result


def _connection_result(result: dict[str, Any]) -> dict[str, Any]:
    result.setdefault("previous_connection", None)
    return result


def _connections_result(result: dict[str, Any]) -> dict[str, Any]:
    if isinstance(result.get("inputs"), list):
        result["inputs"] = [
            {**item, "connection": item.get("connection")} if isinstance(item, dict) else item
            for item in result["inputs"]
        ]
    return result


def _inventory_summary_feature(name: str) -> tuple[str, Callable[[dict[str, Any]], bool]]:
    return (f"{name}:inventory_summary", lambda value: value.get("inventory") == "summary")


def _copy_result(result: dict[str, Any]) -> dict[str, Any]:
    if "include_docked" in result:
        result["include_docked"] = bool(result["include_docked"])
    return result


def _import_result(result: dict[str, Any]) -> dict[str, Any]:
    for field in ("trusted", "replaced", "rollback_performed"):
        if field in result:
            result[field] = bool(result[field])
    return result


def _state_result(result: dict[str, Any]) -> dict[str, Any]:
    if isinstance(result.get("state"), dict):
        state = dict(result["state"])
        for field in OPERATOR_STATE_BOOLEAN_FIELDS:
            if field in state:
                state[field] = bool(state[field])
        result["state"] = state
    return result


def _text_read_result(result: dict[str, Any]) -> dict[str, Any]:
    if "offset" in result:
        result.setdefault("next_offset", None)
    return result


def _chop_values_result(result: dict[str, Any]) -> dict[str, Any]:
    # The Agent wire drops null dict values, so the ordered channel list restores them.
    values = result.get("values")
    if isinstance(result.get("channels"), list) and isinstance(values, dict):
        result["values"] = {name: values.get(name) for name in result["channels"]}
    if "sample_offset" not in result:
        result.setdefault("frame", None)
    return result


def _snapshot_result(result: dict[str, Any]) -> dict[str, Any]:
    result.setdefault("next_cursor", None)
    return result


def _inspection_result(result: dict[str, Any]) -> dict[str, Any]:
    for section, fields in {
        "cook": ("cooked_this_frame", "cooked_previous_frame"),
        "flags": ("display", "render"),
    }.items():
        values = result.get(section)
        if isinstance(values, dict):
            result[section] = {
                **values,
                **{field: bool(values[field]) for field in fields if field in values},
            }
    details = result.get("details")
    if isinstance(details, dict):
        if result.get("family") == "DAT":
            details.setdefault("editing_file", None)
        if result.get("family") == "COMP":
            for side in ("inputs", "outputs"):
                if isinstance(details.get(side), list):
                    details[side] = [
                        {"operator": None, "family": None, **item}
                        if isinstance(item, dict)
                        else item
                        for item in details[side]
                    ]
        for field in ("time_slice", "export", "editable", "template", "compare"):
            if field in details:
                details[field] = bool(details[field])
        result["details"] = details
    return result


def _parameter_descriptor(item: object) -> object:
    if not isinstance(item, dict):
        return item
    descriptor = dict(item)
    for field in (
        "page",
        "unsupported_reason",
        "sequence",
        "source",
        "bounds",
        "max_operator_paths",
    ):
        descriptor.setdefault(field, None)
    expression = descriptor.get("expression")
    if isinstance(expression, dict):
        descriptor["expression"] = {**expression, "source": expression.get("source")}
    menu_default: list[object] | None = [] if descriptor.get("value_kind") == "menu" else None
    descriptor.setdefault("menu_names", menu_default)
    descriptor.setdefault("menu_labels", menu_default)
    return descriptor


def _parameter_list_result(result: dict[str, Any]) -> dict[str, Any]:
    if isinstance(result.get("parameters"), list):
        # The wire drops null menu options; the echoed option says they were left out.
        omitted = {"menu_names": None, "menu_labels": None}
        result["parameters"] = [
            _parameter_descriptor(
                {**omitted, **item}
                if result.get("include_menu_options") is False and isinstance(item, dict)
                else item
            )
            for item in result["parameters"]
        ]
        for item in result["parameters"]:
            if isinstance(item, dict) and isinstance(item.get("value"), dict):
                item["value"] = _parameter_result(item["value"])
    return result


def _parameter_result(result: dict[str, Any]) -> dict[str, Any]:
    result.setdefault("source", None)
    result.setdefault("unsupported_reason", None)
    if result.get("value_type") in {"operator", "python", "sequence", "unknown"}:
        result.setdefault("value", None)
    return result


def _parameter_page_result(result: dict[str, Any]) -> dict[str, Any]:
    for item in result.get("parameters", []):
        if isinstance(item, dict):
            if isinstance(item.get("descriptor"), dict):
                item["descriptor"] = _parameter_descriptor(item["descriptor"])
            if isinstance(item.get("value"), dict):
                item["value"] = _parameter_result(item["value"])
    return result


def _python_result(result: dict[str, Any]) -> dict[str, Any]:
    # The value travels as JSON text, so nulls inside it survive the Agent wire.
    encoded = result.pop("value_json", None)
    result["value"] = json.loads(encoded) if isinstance(encoded, str) else None
    result.setdefault("value_type", "none")
    result.setdefault("value_repr", None)
    result["value_truncated"] = bool(result.get("value_truncated", False))
    for stream in ("stdout", "stderr"):
        result.setdefault(stream, "")
        result[f"{stream}_truncated"] = bool(result.get(f"{stream}_truncated", False))
    return result


def _sequence_result(result: dict[str, Any]) -> dict[str, Any]:
    result.setdefault("max_blocks", None)
    for block in result.get("blocks", []):
        if not isinstance(block, dict):
            continue
        block.setdefault("name", None)
        for parameter in block.get("parameters", []):
            if isinstance(parameter, dict):
                parameter.setdefault("value", None)
    return result


ResultNormalizer = Callable[[dict[str, Any]], dict[str, Any]]
# An optional input feature that only Agents advertising the named capability execute.
CapabilityFeature = tuple[str, Callable[[dict[str, Any]], bool]]


@dataclass(frozen=True)
class CommandDefinition:
    name: str
    input_model: type[StrictModel]
    effect: CommandEffect
    execution_class: ExecutionClass
    result_normalizer: ResultNormalizer = _identity_result
    features: tuple[CapabilityFeature, ...] = ()

    @property
    def batchable(self) -> bool:
        return self.effect is CommandEffect.READ_ONLY and self.name not in NESTING_COMMANDS

    @property
    def frame_batchable(self) -> bool:
        return (
            self.execution_class in {ExecutionClass.FAST_READ, ExecutionClass.BOUNDED_MUTATION}
            and self.name not in NESTING_COMMANDS
        )


# Commands that carry other Commands; neither runs inside a batch.
NESTING_COMMANDS = frozenset({"batch.execute", "plan.execute"})


class CommandEffect(StrEnum):
    READ_ONLY = "read_only"
    MUTATION = "mutation"


class ExecutionClass(StrEnum):
    FAST_READ = "fast_read"
    BOUNDED_SCAN_OR_EXPORT = "bounded_scan_or_export"
    BOUNDED_MUTATION = "bounded_mutation"
    TRUSTED_ASSET_MUTATION = "trusted_asset_mutation"


class CommandCatalog:
    """Small interface over all public Command contract facts."""

    def __init__(self, definitions: tuple[CommandDefinition, ...]) -> None:
        self._definitions = definitions
        self._by_name = {definition.name: definition for definition in definitions}
        if len(self._by_name) != len(definitions):
            raise ValueError("Command names must be unique")

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(definition.name for definition in self._definitions)

    @property
    def capabilities(self) -> tuple[str, ...]:
        """Every Command name and optional feature capability an Agent may advertise."""
        return self.names + tuple(
            capability
            for definition in self._definitions
            for capability, _requested in definition.features
        )

    def required_capabilities(self, command: object) -> frozenset[str]:
        """Return the Agent capabilities a validated Command needs to execute faithfully."""
        name = command.get("name") if isinstance(command, dict) else None
        definition = self._by_name.get(name) if isinstance(name, str) else None
        if definition is None:
            return frozenset({str(name)})
        command_input = command.get("input") if isinstance(command, dict) else None
        if not isinstance(command_input, dict):
            command_input = {}
        required = {definition.name}
        required.update(
            capability for capability, requested in definition.features if requested(command_input)
        )
        if definition.name in NESTING_COMMANDS:
            for nested in command_input.get("commands") or ():
                required.update(self.required_capabilities(nested))
        return frozenset(required)

    @property
    def batch_names(self) -> tuple[str, ...]:
        return tuple(definition.name for definition in self._definitions if definition.batchable)

    @property
    def frame_batch_names(self) -> tuple[str, ...]:
        return tuple(
            definition.name for definition in self._definitions if definition.frame_batchable
        )

    def validate_input(
        self, name: str, value: Any, *, batch: bool = False, frame_batch: bool = False
    ) -> dict[str, Any]:
        definition = self._by_name.get(name)
        if (
            definition is None
            or batch
            and not definition.batchable
            or frame_batch
            and not definition.frame_batchable
        ):
            raise ValueError("unsupported Command")
        return definition.input_model.model_validate(value).model_dump(mode="json")

    def input_model(self, name: str) -> type[StrictModel] | None:
        definition = self._by_name.get(name)
        return definition.input_model if definition is not None else None

    def effect(self, name: str) -> CommandEffect:
        return self._definition(name).effect

    def execution_class(self, name: str) -> ExecutionClass:
        return self._definition(name).execution_class

    def generic_exception_status(self, name: str) -> str:
        return "failed" if self.effect(name) is CommandEffect.READ_ONLY else "unknown"

    def normalize_result(self, command: object, result: object) -> object:
        """Restore public result facts owned by the matching Command definition."""
        if not isinstance(command, dict) or not isinstance(result, dict):
            return result
        name = command.get("name")
        if not isinstance(name, str):
            return result
        normalized = dict(result)
        if name in NESTING_COMMANDS:
            command_input = command.get("input")
            nested_commands = (
                command_input.get("commands") if isinstance(command_input, dict) else None
            )
            nested_results = normalized.get("results")
            if isinstance(nested_commands, list) and isinstance(nested_results, list):
                normalized["results"] = [
                    self._normalize_batch_item(nested_command, item)
                    for nested_command, item in zip(nested_commands, nested_results, strict=False)
                ]
        return self._definition(name).result_normalizer(normalized)

    def _normalize_batch_item(self, command: object, item: object) -> object:
        if isinstance(item, dict) and item.get("ok") is True and "result" in item:
            return {**item, "result": self.normalize_result(command, item["result"])}
        return item

    def _definition(self, name: str) -> CommandDefinition:
        definition = self._by_name.get(name)
        if definition is None:
            raise ValueError("unsupported Command")
        return definition


COMMAND_CATALOG = CommandCatalog(
    (
        CommandDefinition(
            "ops.get", OperatorInput, CommandEffect.READ_ONLY, ExecutionClass.FAST_READ
        ),
        CommandDefinition(
            "ops.inspect",
            InspectOperatorInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
            _inspection_result,
        ),
        CommandDefinition(
            "ops.children",
            ChildrenInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
        ),
        CommandDefinition(
            "ops.connections",
            ConnectionsInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
            _connections_result,
        ),
        CommandDefinition(
            "ops.hierarchy.connections",
            ConnectionsInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
            _connections_result,
        ),
        CommandDefinition(
            "ops.state.get",
            OperatorInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.FAST_READ,
            _state_result,
        ),
        CommandDefinition(
            "ops.state.set",
            SetOperatorStateInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            _state_result,
        ),
        CommandDefinition(
            "dat.text.get",
            TextDatReadInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
            _text_read_result,
            features=(("dat.text.get:offset", lambda value: value.get("offset") is not None),),
        ),
        CommandDefinition(
            "chop.values.get",
            ChopValuesInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.FAST_READ,
            _chop_values_result,
        ),
        CommandDefinition(
            "dat.text.set", TextDatSetInput, CommandEffect.MUTATION, ExecutionClass.BOUNDED_MUTATION
        ),
        CommandDefinition(
            "dat.table.get",
            TableDatReadInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
        ),
        CommandDefinition(
            "dat.table.replace",
            TableDatReplaceInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
        CommandDefinition(
            "dat.table.patch",
            TableDatPatchInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
        CommandDefinition(
            "parameters.get",
            ParameterInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.FAST_READ,
            _parameter_result,
        ),
        CommandDefinition(
            "parameters.page.create",
            CreateParameterPageInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            _parameter_page_result,
        ),
        CommandDefinition(
            "parameters.list",
            ParameterListInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
            _parameter_list_result,
            features=(
                (
                    "parameters.list:options",
                    lambda value: any(
                        key in value
                        for key in (
                            "names",
                            "include_values",
                            "non_default_only",
                            "include_menu_options",
                        )
                    ),
                ),
            ),
        ),
        CommandDefinition(
            "parameters.set",
            SetParameterInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            _parameter_result,
        ),
        CommandDefinition(
            "parameters.menu.set",
            SetMenuOptionsInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
        CommandDefinition(
            "parameters.pulse",
            ParameterInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
        CommandDefinition(
            "parameters.sequence.get",
            SequenceInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
            _sequence_result,
        ),
        CommandDefinition(
            "parameters.sequence.replace",
            ReplaceSequenceInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            _sequence_result,
        ),
        CommandDefinition(
            "ops.create",
            CreateOperatorInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
        CommandDefinition(
            "ops.rename",
            RenameOperatorInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
        CommandDefinition(
            "ops.destroy",
            DestroyOperatorInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            features=(_inventory_summary_feature("ops.destroy"),),
        ),
        CommandDefinition(
            "ops.copy",
            CopyOperatorInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            _copy_result,
            features=(_inventory_summary_feature("ops.copy"),),
        ),
        CommandDefinition(
            "ops.move",
            MoveOperatorInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            features=(_inventory_summary_feature("ops.move"),),
        ),
        CommandDefinition(
            "ops.tox.import",
            ImportToxInput,
            CommandEffect.MUTATION,
            ExecutionClass.TRUSTED_ASSET_MUTATION,
            _import_result,
            (
                ("ops.tox.import:root_child", lambda value: value.get("root_child") is not None),
                _inventory_summary_feature("ops.tox.import"),
            ),
        ),
        CommandDefinition(
            "ops.connect",
            ConnectOperatorsInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            _connection_result,
        ),
        CommandDefinition(
            "ops.disconnect",
            DisconnectOperatorsInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
        CommandDefinition(
            "ops.hierarchy.connect",
            ConnectOperatorsInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
            _connection_result,
        ),
        CommandDefinition(
            "ops.hierarchy.disconnect",
            DisconnectOperatorsInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
        CommandDefinition(
            "project.snapshot",
            SnapshotInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
            _snapshot_result,
            features=(
                (
                    "project.snapshot:options",
                    lambda value: any(
                        key in value for key in ("paginate", "cursor", "include_connections")
                    ),
                ),
            ),
        ),
        CommandDefinition(
            "project.metadata",
            ProjectMetadataInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
        ),
        CommandDefinition(
            "project.save",
            ProjectSaveInput,
            CommandEffect.MUTATION,
            ExecutionClass.TRUSTED_ASSET_MUTATION,
        ),
        CommandDefinition(
            "binary.export",
            BinaryExportInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
        ),
        CommandDefinition(
            "events.read",
            EventsReadInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
        ),
        CommandDefinition(
            "python.execute",
            PythonExecuteInput,
            CommandEffect.MUTATION,
            # Trusted code, like a trusted TOX: never batched, never inside a Frame Batch.
            ExecutionClass.TRUSTED_ASSET_MUTATION,
            _python_result,
        ),
        CommandDefinition(
            "batch.execute",
            BatchExecuteInput,
            CommandEffect.READ_ONLY,
            ExecutionClass.BOUNDED_SCAN_OR_EXPORT,
            features=(
                # Every batch needs an Agent that reports each read as ok/result or ok/error.
                ("batch.execute:item_results", lambda _value: True),
            ),
        ),
        CommandDefinition(
            "plan.execute",
            PlanExecuteInput,
            CommandEffect.MUTATION,
            ExecutionClass.BOUNDED_MUTATION,
        ),
    )
)


CommandInput = (
    OperatorInput
    | ChildrenInput
    | ConnectionsInput
    | InspectOperatorInput
    | SetOperatorStateInput
    | ChopValuesInput
    | TextDatReadInput
    | TextDatSetInput
    | TableDatReadInput
    | TableDatReplaceInput
    | TableDatPatchInput
    | CreateOperatorInput
    | RenameOperatorInput
    | DestroyOperatorInput
    | CopyOperatorInput
    | MoveOperatorInput
    | ImportToxInput
    | ConnectOperatorsInput
    | DisconnectOperatorsInput
    | ParameterListInput
    | ParameterInput
    | CreateParameterPageInput
    | SetParameterInput
    | SetMenuOptionsInput
    | SequenceInput
    | ReplaceSequenceInput
    | SnapshotInput
    | ProjectMetadataInput
    | ProjectSaveInput
    | BinaryExportInput
    | EventsReadInput
    | PythonExecuteInput
    | BatchExecuteInput
    | PlanExecuteInput
)
