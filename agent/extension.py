"""Canonical Agent Component extension source loaded by TouchDesigner."""

import ast
import base64
import builtins
import collections
import contextlib
import hashlib
import io
import json
import linecache
import math
import os
import re
import time
import traceback
import uuid
from pathlib import Path
from typing import ClassVar

try:
    import td as _td_runtime
except ImportError:  # Outside the locked TouchDesigner runtime during unit tests.
    _td_runtime = None

if not hasattr(builtins, "_td_cli_runtime_session_id"):
    builtins._td_cli_runtime_session_id = str(uuid.uuid4())


class AgentCommandError(Exception):
    def __init__(self, code, details=None):
        super().__init__(code)
        self.code = code
        self.details = dict(details or {})


class OperatorCatalog:
    """Agent-side view of the embedded locked-build create catalog."""

    def __init__(self, manifest):
        self.touchdesigner_build = str(manifest["touchdesigner_build"])
        self.entries = {str(entry["op_type"]): entry for entry in manifest["operators"]}

    def require_creatable(self, op_type, allow_conditional=False):
        entry = self.entries.get(op_type)
        status = None if entry is None else entry.get("status")
        if status == "supported":
            return status
        if status == "conditional":
            if allow_conditional:
                return status
            raise AgentCommandError("operator_type_conditional")
        raise AgentCommandError("operator_type_unsupported")


class OperatorControl:
    """Execute typed Commands against one TouchDesigner Operator graph."""

    HANDLERS: ClassVar[dict] = {
        "ops.children": "_children",
        "ops.connect": "_connect_operators",
        "ops.connections": "_connections",
        "ops.hierarchy.connections": "_hierarchy_connections",
        "ops.hierarchy.connect": "_connect_hierarchy",
        "ops.hierarchy.disconnect": "_disconnect_hierarchy",
        "ops.copy": "_copy_operator",
        "ops.create": "_create_operator",
        "ops.disconnect": "_disconnect_operators",
        "ops.destroy": "_destroy_requested_operator",
        "ops.get": "_get_operator",
        "ops.inspect": "_inspect_operator",
        "ops.move": "_move_operator",
        "ops.rename": "_rename_operator",
        "ops.state.get": "_get_operator_state",
        "ops.state.set": "_set_operator_state",
        "ops.tox.import": "_import_tox",
        "chop.values.get": "_get_chop_values",
        "dat.text.get": "_get_text_dat",
        "dat.text.set": "_set_text_dat",
        "dat.table.get": "_get_table_dat",
        "dat.table.replace": "_replace_table_dat",
        "dat.table.patch": "_patch_table_dat",
        "parameters.get": "_get_parameter",
        "parameters.page.create": "_create_parameter_page",
        "parameters.list": "_list_parameters",
        "parameters.menu.set": "_set_menu_options",
        "parameters.pulse": "_pulse_parameter",
        "parameters.set": "_set_parameter",
        "parameters.sequence.get": "_get_parameter_sequence",
        "parameters.sequence.replace": "_replace_parameter_sequence",
    }
    STATE_FIELDS: ClassVar[tuple] = (
        ("node_x", "nodeX", "integer"),
        ("node_y", "nodeY", "integer"),
        ("node_width", "nodeWidth", "integer"),
        ("node_height", "nodeHeight", "integer"),
        ("color", "color", "color"),
        ("comment", "comment", "string"),
        ("bypass", "bypass", "boolean"),
        ("viewer", "viewer", "boolean"),
        ("expose", "expose", "boolean"),
        ("lock", "lock", "boolean"),
        ("display", "display", "boolean"),
        ("render", "render", "boolean"),
    )
    MAX_DAT_CONTENT_BYTES = 32_768
    MAX_CHOP_VALUES = 4096
    MAX_SUMMARY_BOUNDARY_CONNECTIONS = 512
    MAX_TABLE_ROWS = 256
    MAX_TABLE_COLUMNS = 256
    MAX_TABLE_CELLS = 4096
    MAX_TABLE_CELL_BYTES = 16_384
    MAX_MULTI_OP_PATHS = 256
    MAX_SEQUENCE_BLOCKS = 128
    MAX_SEQUENCE_PARAMETERS = 256
    MAX_HIERARCHY_TRAVERSAL = 1000
    MAX_INSPECTION_STRING_BYTES = 4096
    MAX_TOX_FILE_BYTES = 67_108_864
    INSPECTION_FAMILIES = ("CHOP", "DAT", "TOP", "SOP", "POP", "MAT", "COMP")

    def __init__(self, operator_lookup, operator_catalog, protected_path=None, passive_lookup=None):
        self.operator_lookup = operator_lookup
        self.operator_catalog = operator_catalog
        self.protected_path = str(protected_path) if protected_path is not None else None
        self.passive_lookup = passive_lookup or (lambda operator: operator)

    def execute(self, command):
        name = command["name"]
        payload = command["input"]
        handler_name = self.HANDLERS.get(name)
        if handler_name is None:
            raise AgentCommandError("command_unsupported")
        return getattr(self, handler_name)(payload)

    def _operator(self, payload):
        operator = self.operator_lookup(payload["operator_path"])
        if operator is None or str(operator.path) != payload["operator_path"]:
            raise AgentCommandError("operator_not_found")
        return operator

    def _get_operator(self, payload):
        return self._operator_result(self._operator(payload))

    def _inspect_operator(self, payload):
        operator = self._operator(payload)
        family = str(operator.family)
        if family not in self.INSPECTION_FAMILIES:
            raise AgentCommandError("operator_family_unsupported")
        inspected = self.passive_lookup(operator)
        try:
            result = {
                "operator_path": str(operator.path),
                "op_type": str(operator.OPType),
                "family": family,
                "snapshot": "passive",
                "memory": {
                    "cpu_bytes": self._nonnegative_integer(inspected.cpuMemory),
                    "gpu_bytes": self._nonnegative_integer(inspected.gpuMemory),
                },
                "cook": {
                    "cpu_ms": self._finite_number(inspected.cpuCookTime),
                    "gpu_ms": self._finite_number(inspected.gpuCookTime),
                    "cooked_this_frame": bool(inspected.cookedThisFrame),
                    "cooked_previous_frame": bool(inspected.cookedPreviousFrame),
                },
                "flags": {
                    "display": bool(inspected.display),
                    "render": bool(inspected.render),
                },
                "details": getattr(self, "_inspect_" + family.lower())(
                    inspected, payload["max_items"]
                ),
            }
        except AgentCommandError:
            raise
        except Exception as error:
            if self.operator_lookup(str(operator.path)) is not operator:
                raise AgentCommandError("family_inspection_outcome_unknown") from error
            raise AgentCommandError("family_inspection_unavailable") from error
        if self.operator_lookup(str(operator.path)) is not operator:
            raise AgentCommandError("family_inspection_outcome_unknown")
        return result

    def _inspect_chop(self, operator, max_items):
        channel_count = self._nonnegative_integer(operator.numChans)
        self._require_inspection_bound(channel_count, max_items)
        channels = list(operator.chans())
        if len(channels) != channel_count:
            raise AgentCommandError("family_inspection_unavailable")
        return {
            "channel_count": channel_count,
            "channel_names": [self._inspection_string(channel.name) for channel in channels],
            "sample_count": self._nonnegative_integer(operator.numSamples),
            "sample_rate": self._finite_number(operator.rate),
            "start_index": self._finite_number(operator.start),
            "end_index": self._finite_number(operator.end),
            "time_slice": bool(operator.isTimeSlice),
            "export": bool(operator.export),
            "export_changes": self._nonnegative_integer(operator.exportChanges),
        }

    def _inspect_dat(self, operator, _max_items):
        is_table = bool(operator.isTable)
        is_text = bool(operator.isText)
        if is_table == is_text:
            raise AgentCommandError("family_inspection_unavailable")
        editing_file = operator.editingFile
        return {
            "dat_kind": "table" if is_table else "text",
            "editable": bool(operator.isEditable),
            "row_count": self._nonnegative_integer(operator.numRows),
            "column_count": self._nonnegative_integer(operator.numCols),
            "export": bool(operator.export),
            "editing_file": None if editing_file is None else self._inspection_string(editing_file),
        }

    def _inspect_top(self, operator, _max_items):
        return {
            "resolution": {
                "width": self._nonnegative_integer(operator.width),
                "height": self._nonnegative_integer(operator.height),
                "depth": self._nonnegative_integer(operator.depth),
            },
            "aspect": self._finite_number(operator.aspect),
            "aspect_width": self._finite_number(operator.aspectWidth),
            "aspect_height": self._finite_number(operator.aspectHeight),
            "pixel_format": self._inspection_string(operator.pixelFormat),
            "pixel_format_name": self._inspection_string(operator.pixelFormatName),
            "current_pass": self._integer(operator.curPass),
            "newest_slice_w_offset": self._finite_number(operator.newestSliceWOffset),
        }

    def _inspect_sop(self, operator, max_items):
        return {
            "counts": {
                "points": self._nonnegative_integer(operator.numPoints),
                "primitives": self._nonnegative_integer(operator.numPrims),
                "vertices": self._nonnegative_integer(operator.numVertices),
            },
            "bounds": self._inspection_bounds(operator),
            "attributes": {
                "point": self._inspection_attributes(operator.pointAttribs, max_items),
                "vertex": self._inspection_attributes(operator.vertexAttribs, max_items),
                "primitive": self._inspection_attributes(operator.primAttribs, max_items),
            },
            "groups": {
                "point": self._inspection_names(operator.pointGroups, max_items),
                "primitive": self._inspection_names(operator.primGroups, max_items),
            },
            "template": bool(operator.template),
            "compare": bool(operator.compare),
        }

    def _inspect_pop(self, operator, max_items):
        dimension = list(operator.dimension)
        self._require_inspection_bound(len(dimension), max_items)
        return {
            "dimension": [self._nonnegative_integer(value) for value in dimension],
            "max_vertices_per_line_strip": self._nonnegative_integer(operator.maxVertsPerLineStrip),
            "allocated": {
                "points": self._nonnegative_integer(operator.numPoints(max=True)),
                "primitives": self._nonnegative_integer(operator.numPrims(max=True)),
                "vertices": self._nonnegative_integer(operator.numVerts(max=True)),
            },
            "template": bool(operator.template),
            "compare": bool(operator.compare),
        }

    @staticmethod
    def _inspect_mat(_operator, _max_items):
        return {}

    def _inspect_comp(self, operator, max_items):
        """Summarize a COMP's interface: connectors by In/Out Operator, children, custom pages."""

        def connectors(items, inner_name):
            result = []
            for connector in items:
                inner = getattr(connector, inner_name, None)
                result.append(
                    {
                        "index": self._nonnegative_integer(connector.index),
                        "operator": None if inner is None else self._inspection_string(inner.name),
                        "family": None if inner is None else str(inner.family),
                    }
                )
            return result

        inputs = list(operator.inputConnectors)
        outputs = list(operator.outputConnectors)
        pages = list(operator.customPages)
        page_parameters = [list(page.pars) for page in pages]
        self._require_inspection_bound(
            len(inputs) + len(outputs) + len(pages) + sum(map(len, page_parameters)), max_items
        )
        return {
            "child_count": len(operator.children),
            "inputs": connectors(inputs, "inOP"),
            "outputs": connectors(outputs, "outOP"),
            "hierarchy_inputs": len(operator.inputCOMPConnectors),
            "hierarchy_outputs": len(operator.outputCOMPConnectors),
            "custom_pages": [
                {
                    "name": self._inspection_string(page.name),
                    "parameters": [self._inspection_string(item.name) for item in parameters],
                }
                for page, parameters in zip(pages, page_parameters, strict=True)
            ],
        }

    @classmethod
    def _inspection_bounds(cls, operator):
        result = {
            name: [cls._finite_number(value) for value in list(getattr(operator, name))]
            for name in ("min", "max", "center", "size")
        }
        if any(len(position) != 3 for position in result.values()):
            raise AgentCommandError("family_inspection_unavailable")
        return result

    @classmethod
    def _inspection_attributes(cls, attributes, max_items):
        cls._require_inspection_bound(len(attributes), max_items)
        snapshot = list(attributes)
        if len(snapshot) != len(attributes):
            raise AgentCommandError("family_inspection_unavailable")
        return [
            {
                "name": cls._inspection_string(attribute.name),
                "value_type": cls._inspection_string(
                    getattr(attribute.type, "__name__", str(attribute.type))
                ),
                "size": cls._nonnegative_integer(attribute.size),
                "is_array": bool(attribute.isArray),
                "array_size": cls._nonnegative_integer(attribute.arraySize),
                "matrix_rows": cls._nonnegative_integer(attribute.numMatRows),
                "matrix_columns": cls._nonnegative_integer(attribute.numMatCols),
            }
            for attribute in snapshot
        ]

    @classmethod
    def _inspection_names(cls, values, max_items):
        names = list(values.keys()) if isinstance(values, dict) else list(values)
        cls._require_inspection_bound(len(names), max_items)
        return sorted(cls._inspection_string(name) for name in names)

    @classmethod
    def _inspection_string(cls, value):
        text = str(value)
        if len(text.encode("utf-8")) > cls.MAX_INSPECTION_STRING_BYTES:
            raise AgentCommandError("result_too_large")
        return text

    @staticmethod
    def _require_inspection_bound(count, max_items):
        if count > max_items:
            raise AgentCommandError("result_too_large")

    @staticmethod
    def _nonnegative_integer(value):
        if type(value) is not int or value < 0:
            raise AgentCommandError("family_inspection_unavailable")
        return value

    @staticmethod
    def _integer(value):
        if type(value) is int:
            return value
        if type(value) is float and math.isfinite(value) and value.is_integer():
            return int(value)
        else:
            raise AgentCommandError("family_inspection_unavailable")

    @staticmethod
    def _finite_number(value):
        number = float(value)
        if not math.isfinite(number):
            raise AgentCommandError("family_inspection_unavailable")
        return number

    def _get_chop_values(self, payload):
        """Read current or ranged CHOP sample values without creating any Operator."""
        operator = self._operator(payload)
        if str(operator.family) != "CHOP":
            raise AgentCommandError("operator_family_unsupported")
        channels = list(operator.chans())
        wanted = payload.get("channels")
        if wanted is not None:
            by_name = {str(channel.name): channel for channel in channels}
            if any(name not in by_name for name in wanted):
                raise AgentCommandError("chop_channel_not_found")
            channels = [by_name[name] for name in wanted]
        non_finite = 0

        def number(value):
            nonlocal non_finite
            value = float(value)
            if math.isfinite(value):
                return value
            non_finite += 1
            return None

        offset = payload.get("sample_offset")
        if offset is None:
            self._require_inspection_bound(len(channels), self.MAX_CHOP_VALUES)
            values = {str(channel.name): number(channel.eval()) for channel in channels}
            clock = getattr(_td_runtime, "absTime", None) or getattr(builtins, "absTime", None)
            frame = getattr(clock, "frame", None)
            return {
                "operator_path": str(operator.path),
                "frame": frame,
                "channels": list(values),
                "values": values,
                "non_finite_count": non_finite,
            }
        total = int(operator.numSamples)
        indexes = range(offset, min(offset + payload["sample_count"], total))
        self._require_inspection_bound(len(channels) * len(indexes), self.MAX_CHOP_VALUES)
        return {
            "operator_path": str(operator.path),
            "sample_offset": offset,
            "sample_rate": float(operator.rate),
            "total_samples": total,
            "channels": [str(channel.name) for channel in channels],
            "values": {
                str(channel.name): [number(channel[index]) for index in indexes]
                for channel in channels
            },
            "non_finite_count": non_finite,
        }

    def _get_text_dat(self, payload):
        # Any text-content DAT is readable, including Execute-family callbacks; writes stay
        # limited to Text DATs.
        operator = self._operator(payload)
        if str(operator.family) != "DAT" or not getattr(operator, "isText", False):
            raise AgentCommandError("dat_type_mismatch")
        try:
            text = str(operator.text)
            byte_count = len(text.encode("utf-8"))
        except Exception as error:
            raise AgentCommandError("dat_content_unavailable") from error
        if payload.get("offset") is not None:
            return self._text_chunk(operator, text, payload["offset"], payload["max_bytes"])
        if byte_count > payload["max_bytes"]:
            raise AgentCommandError("result_too_large")
        return {
            "operator_path": str(operator.path),
            "op_type": str(operator.OPType),
            "dat_kind": "text",
            "text": text,
            "utf8_bytes": byte_count,
        }

    @staticmethod
    def _text_chunk(operator, text, offset, max_bytes):
        """Return whole UTF-8 characters starting at a byte offset, with the next offset."""
        data = text.encode("utf-8")

        def continuation(index):
            return index < len(data) and data[index] & 0xC0 == 0x80

        if offset > len(data) or continuation(offset):
            raise AgentCommandError("invalid_arguments")
        end = min(offset + max_bytes, len(data))
        while continuation(end):
            end -= 1
        if end == offset and offset < len(data):
            raise AgentCommandError("result_too_large")
        return {
            "operator_path": str(operator.path),
            "op_type": str(operator.OPType),
            "dat_kind": "text",
            "text": data[offset:end].decode("utf-8"),
            "utf8_bytes": end - offset,
            "offset": offset,
            "next_offset": end if end < len(data) else None,
            "total_utf8_bytes": len(data),
            "text_sha256": hashlib.sha256(data).hexdigest(),
        }

    def _set_text_dat(self, payload):
        operator = self._require_dat(payload, "textDAT")
        path = str(operator.path)
        self._require_dat_mutable(operator)
        before = self._text_dat_snapshot(operator)

        def apply():
            operator.text = payload["text"]

        def read():
            return self._text_dat_snapshot(operator)

        text = self._mutate_dat(
            path,
            before,
            payload["text"],
            apply,
            read,
            lambda snapshot: setattr(operator, "text", snapshot),
            "text_dat",
        )
        return {
            "operator_path": path,
            "dat_kind": "text",
            "text": text,
            "utf8_bytes": len(text.encode("utf-8")),
        }

    def _get_table_dat(self, payload):
        operator = self._operator(payload)
        if str(operator.family) != "DAT" or not operator.isTable:
            raise AgentCommandError("dat_type_mismatch")
        try:
            total_rows = int(operator.numRows)
            total_columns = int(operator.numCols)
            row_stop = min(total_rows, payload["row_offset"] + payload["row_count"])
            column_stop = min(total_columns, payload["column_offset"] + payload["column_count"])
            rows = self._table_rows(
                operator,
                payload["row_offset"],
                row_stop,
                payload["column_offset"],
                column_stop,
            )
            byte_count = self._table_byte_count(rows)
            if any(
                len(cell.encode("utf-8")) > self.MAX_TABLE_CELL_BYTES
                for row in rows
                for cell in row
            ):
                raise AgentCommandError("result_too_large")
        except Exception as error:
            if isinstance(error, AgentCommandError):
                raise
            raise AgentCommandError("dat_content_unavailable") from error
        if byte_count > payload["max_bytes"]:
            raise AgentCommandError("result_too_large")
        return {
            "operator_path": str(operator.path),
            "dat_kind": "table",
            "total_rows": total_rows,
            "total_columns": total_columns,
            "row_offset": payload["row_offset"],
            "column_offset": payload["column_offset"],
            "rows": rows,
            "utf8_bytes": byte_count,
        }

    def _replace_table_dat(self, payload):
        operator = self._require_dat(payload, "tableDAT")
        return self._mutate_table_dat(operator, payload["rows"], "table_dat")

    def _patch_table_dat(self, payload):
        operator = self._require_dat(payload, "tableDAT")
        rows = payload["rows"]
        row_offset = payload["row_offset"]
        column_offset = payload["column_offset"]
        try:
            total_rows = int(operator.numRows)
            total_columns = int(operator.numCols)
        except Exception as error:
            raise AgentCommandError("dat_content_unavailable") from error
        if row_offset + len(rows) > total_rows or column_offset + len(rows[0]) > total_columns:
            raise AgentCommandError("table_dat_patch_out_of_bounds")
        path = str(operator.path)
        self._require_dat_mutable(operator)
        before = self._table_dat_snapshot(operator)
        expected = [list(row) for row in before]
        for row_index, row in enumerate(rows, start=row_offset):
            for column_index, value in enumerate(row, start=column_offset):
                expected[row_index][column_index] = value

        def apply():
            for row_index, row in enumerate(rows, start=row_offset):
                for column_index, value in enumerate(row, start=column_offset):
                    operator[row_index, column_index].val = value

        after = self._mutate_dat(
            path,
            before,
            expected,
            apply,
            lambda: self._table_dat_snapshot(operator),
            lambda snapshot: self._write_table_rows(operator, snapshot),
            "table_dat",
        )
        return self._complete_table_result(path, after)

    def _mutate_table_dat(self, operator, rows, error_prefix):
        path = str(operator.path)
        self._require_dat_mutable(operator)
        before = self._table_dat_snapshot(operator)
        after = self._mutate_dat(
            path,
            before,
            rows,
            lambda: self._write_table_rows(operator, rows),
            lambda: self._table_dat_snapshot(operator),
            lambda snapshot: self._write_table_rows(operator, snapshot),
            error_prefix,
        )
        return self._complete_table_result(path, after)

    def _mutate_dat(self, path, before, expected, apply, read, restore, error_prefix):
        try:
            apply()
            after = read()
            if after != expected:
                raise RuntimeError("DAT readback mismatch")
            return after
        except Exception as error:
            if self.operator_lookup(path) is None:
                raise AgentCommandError(f"{error_prefix}_outcome_unknown") from error
            try:
                restore(before)
                if read() != before:
                    raise RuntimeError("DAT rollback verification failed")
            except Exception as rollback_error:
                if self.operator_lookup(path) is None:
                    raise AgentCommandError(f"{error_prefix}_outcome_unknown") from rollback_error
                raise AgentCommandError(f"{error_prefix}_rollback_failed") from rollback_error
            raise AgentCommandError(f"{error_prefix}_write_failed") from error

    def _require_dat(self, payload, op_type):
        operator = self._operator(payload)
        if str(operator.OPType) != op_type:
            raise AgentCommandError("dat_type_mismatch")
        return operator

    def _require_dat_mutable(self, operator):
        self._require_mutable_path(str(operator.path))
        try:
            file_parameter = getattr(operator.par, "file", None)
            sync_parameter = getattr(operator.par, "syncfile", None)
            file_path = "" if file_parameter is None else str(file_parameter.eval() or "")
            sync_file = False if sync_parameter is None else bool(sync_parameter.eval())
            locked = bool(operator.lock)
            replicated = getattr(operator, "replicator", None) is not None
            cloned = self._has_clone_ancestor(operator)
        except Exception as error:
            raise AgentCommandError("dat_content_unavailable") from error
        if file_path or sync_file or locked or replicated or cloned:
            raise AgentCommandError("dat_content_not_writable")

    @staticmethod
    def _has_clone_ancestor(operator):
        parent_method = getattr(operator, "parent", None)
        ancestor = parent_method() if callable(parent_method) else None
        while ancestor is not None:
            clone_parameter = getattr(getattr(ancestor, "par", None), "clone", None)
            if clone_parameter is not None and str(clone_parameter.eval() or ""):
                return True
            parent_method = getattr(ancestor, "parent", None)
            ancestor = parent_method() if callable(parent_method) else None
        return False

    @classmethod
    def _text_dat_snapshot(cls, operator):
        try:
            text = str(operator.text)
        except Exception as error:
            raise AgentCommandError("dat_content_unavailable") from error
        if len(text.encode("utf-8")) > cls.MAX_DAT_CONTENT_BYTES:
            raise AgentCommandError("dat_content_too_large")
        return text

    @classmethod
    def _table_dat_snapshot(cls, operator):
        try:
            row_count = int(operator.numRows)
            column_count = int(operator.numCols)
            if (
                row_count > cls.MAX_TABLE_ROWS
                or column_count > cls.MAX_TABLE_COLUMNS
                or row_count * column_count > cls.MAX_TABLE_CELLS
            ):
                raise AgentCommandError("dat_content_too_large")
            rows = cls._table_rows(operator, 0, row_count, 0, column_count)
        except Exception as error:
            if isinstance(error, AgentCommandError):
                raise
            raise AgentCommandError("dat_content_unavailable") from error
        if cls._table_byte_count(rows) > cls.MAX_DAT_CONTENT_BYTES or any(
            len(cell.encode("utf-8")) > cls.MAX_TABLE_CELL_BYTES for row in rows for cell in row
        ):
            raise AgentCommandError("dat_content_too_large")
        return rows

    @staticmethod
    def _table_rows(operator, row_start, row_stop, column_start, column_stop):
        return [
            [str(operator[row, column].val) for column in range(column_start, column_stop)]
            for row in range(row_start, row_stop)
        ]

    @staticmethod
    def _write_table_rows(operator, rows):
        operator.clear()
        if not rows:
            return
        operator.setSize(len(rows), len(rows[0]))
        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row):
                operator[row_index, column_index].val = value

    @staticmethod
    def _table_byte_count(rows):
        return sum(len(cell.encode("utf-8")) for row in rows for cell in row)

    @classmethod
    def _complete_table_result(cls, path, rows):
        return {
            "operator_path": path,
            "dat_kind": "table",
            "total_rows": len(rows),
            "total_columns": len(rows[0]) if rows else 0,
            "rows": rows,
            "utf8_bytes": cls._table_byte_count(rows),
        }

    def _create_parameter_page(self, payload):
        operator = self._operator(payload)
        path = str(operator.path)
        self._require_mutable_path(path)
        if not getattr(operator, "isCOMP", False):
            raise AgentCommandError("operator_family_unsupported")
        page_name = payload["page"]
        definitions = payload["parameters"]
        if any(str(page.name) == page_name for page in operator.pages + operator.customPages):
            raise AgentCommandError("parameter_page_exists")
        if any(getattr(operator.par, item["name"], None) is not None for item in definitions):
            raise AgentCommandError("parameter_exists")
        page = None
        try:
            page = operator.appendCustomPage(page_name)
            methods = {"float": "appendFloat", "toggle": "appendToggle", "menu": "appendMenu"}
            created = []
            for item in definitions:
                parameter = getattr(page, methods[item["kind"]])(
                    item["name"], label=item["label"], replace=False
                )[0]
                if item["kind"] == "float":
                    parameter.min = parameter.normMin = item["minimum"]
                    parameter.max = parameter.normMax = item["maximum"]
                    parameter.clampMin = parameter.clampMax = True
                elif item["kind"] == "menu":
                    parameter.menuNames = item["menu_names"]
                    parameter.menuLabels = item["menu_labels"]
                parameter.default = item["default"]
                parameter.val = item["default"]
                if not self._custom_parameter_matches(parameter, item, page_name):
                    raise AgentCommandError("parameter_page_verification_failed")
                created.append(
                    {
                        "descriptor": self._parameter_metadata(
                            parameter, builtin=False, custom=True
                        ),
                        "value": self._parameter_result(operator, item["name"], parameter),
                    }
                )
            return {"operator_path": path, "page": page_name, "parameters": created}
        except Exception as error:
            if self.operator_lookup(path) is None:
                raise AgentCommandError("parameter_page_outcome_unknown") from error
            try:
                if page is not None:
                    page.destroy()
                if any(str(p.name) == page_name for p in operator.customPages):
                    raise RuntimeError("page still present")
            except Exception as rollback_error:
                if self.operator_lookup(path) is None:
                    raise AgentCommandError("parameter_page_outcome_unknown") from rollback_error
                raise AgentCommandError("parameter_page_rollback_failed") from rollback_error
            raise AgentCommandError("parameter_page_failed") from error

    @staticmethod
    def _custom_parameter_matches(parameter, item, page_name):
        if (
            str(parameter.name) != item["name"]
            or str(parameter.label) != item["label"]
            or str(parameter.page.name) != page_name
            or str(parameter.style).lower() != item["kind"]
            or parameter.eval() != item["default"]
            or parameter.default != item["default"]
        ):
            return False
        if item["kind"] == "float":
            return (
                parameter.min == parameter.normMin == item["minimum"]
                and parameter.max == parameter.normMax == item["maximum"]
                and parameter.clampMin
                and parameter.clampMax
            )
        if item["kind"] == "menu":
            return (
                list(parameter.menuNames) == item["menu_names"]
                and list(parameter.menuLabels) == item["menu_labels"]
            )
        return True

    def _set_menu_options(self, payload):
        operator, parameter = self._parameter_for_payload(payload)
        path = str(operator.path)
        operator_id = getattr(operator, "id", None)
        self._require_mutable_path(path)
        self._require_parameter_writable(parameter)
        if self._parameter_value_kind(parameter) != "menu":
            raise AgentCommandError("parameter_type_unsupported")
        if (
            not getattr(parameter, "isCustom", False)
            or getattr(parameter, "menuSource", None)
            or self._parameter_mode(parameter) != "constant"
        ):
            raise AgentCommandError("parameter_menu_not_writable")
        before = self._menu_state(parameter)
        names = payload["menu_names"]
        preserve = payload["preserve"]
        value = self._mapped_menu_item(before["names"], before["value"], names, preserve)
        default = before["default"]
        if default in before["names"]:
            default = self._mapped_menu_item(before["names"], default, names, preserve)
        expected = {
            "names": names,
            "labels": payload["menu_labels"],
            "value": value,
            "default": default,
            "index": names.index(value),
        }
        trace = {"pinned_default": False}
        try:
            self._write_menu_state(parameter, expected, before["default"], trace)
            if self._menu_state(parameter) != expected:
                raise RuntimeError("menu readback mismatch")
        except Exception as error:
            self._rollback_menu_state(path, operator_id, payload["parameter"], before, error)
            if trace["pinned_default"]:
                # The readback matches, but TD cannot return a pinned default to implicit.
                raise AgentCommandError("parameter_rollback_failed") from error
            raise AgentCommandError("parameter_write_rejected") from error
        return {
            "operator_path": path,
            "parameter": payload["parameter"],
            "preserve": preserve,
            "menu_names": expected["names"],
            "menu_labels": expected["labels"],
            "before": {key: before[key] for key in ("value", "index", "default")},
            "after": {key: expected[key] for key in ("value", "index", "default")},
        }

    @staticmethod
    def _mapped_menu_item(old_names, item, new_names, preserve):
        if item not in old_names:
            raise AgentCommandError("parameter_value_invalid")
        if preserve == "name":
            if item not in new_names:
                raise AgentCommandError("parameter_value_invalid")
            return item
        index = old_names.index(item)
        if index >= len(new_names):
            raise AgentCommandError("parameter_value_invalid")
        return new_names[index]

    @staticmethod
    def _menu_state(parameter):
        index = parameter.menuIndex
        return {
            "names": [str(item) for item in parameter.menuNames],
            "labels": [str(item) for item in parameter.menuLabels],
            "value": str(parameter.eval()),
            "default": str(parameter.default),
            "index": None if index is None else int(index),
        }

    def _rollback_menu_state(self, path, operator_id, name, before, cause):
        """Restore the prior menu on the same live Par, or report the outcome unknown.

        Uses the path and id captured before mutation: a destroyed OP wrapper can raise
        on attribute access, and a replacement at the same path must not be written.
        """
        try:
            current = self.operator_lookup(path)
            same = (
                current is not None
                and str(current.path) == path
                and getattr(current, "id", None) == operator_id
            )
            parameter = self._parameter(current, name) if same else None
        except Exception as error:
            raise AgentCommandError("parameter_outcome_unknown") from error
        if parameter is None:
            raise AgentCommandError("parameter_outcome_unknown") from cause
        try:
            self._write_menu_state(parameter, before, before["default"], {})
            if self._menu_state(parameter) != before:
                raise RuntimeError("menu rollback verification failed")
        except Exception as rollback_error:
            if self.operator_lookup(path) is None:
                raise AgentCommandError("parameter_outcome_unknown") from rollback_error
            raise AgentCommandError("parameter_rollback_failed") from rollback_error

    @staticmethod
    def _write_menu_state(parameter, state, previous_default, trace):
        # TD 2025.32050 pairs assigned names with the current labels, truncating to the
        # shorter list, and fills names added by longer labels from those labels. Writing
        # names again after the labels define the length yields the exact pairs.
        parameter.menuNames = state["names"]
        parameter.menuLabels = state["labels"]
        parameter.menuNames = state["names"]
        # A default naming no option is kept as it is; only write one that differs. An
        # assigned default never moves with names, so one that moved was never assigned:
        # writing it pins it, and TD offers no way to make it implicit again.
        current = str(parameter.default)
        if current != state["default"]:
            trace["pinned_default"] = current != previous_default
            parameter.default = state["default"]
        parameter.val = state["value"]

    def _get_operator_state(self, payload):
        operator = self._operator(payload)
        try:
            state = self._operator_state(operator)
        except Exception as error:
            raise AgentCommandError("operator_state_unavailable") from error
        return {"operator_path": str(operator.path), "state": state}

    def _set_operator_state(self, payload):
        operator = self._operator(payload)
        path = str(operator.path)
        self._require_mutable_path(path)
        try:
            before = self._operator_state(operator)
        except Exception as error:
            raise AgentCommandError("operator_state_unavailable") from error
        applied_fields = []
        try:
            for field, _, _ in self.STATE_FIELDS:
                value = payload.get(field)
                if value is None:
                    continue
                applied_fields.append(field)
                self._apply_operator_state_field(operator, field, value)
            state = self._operator_state(operator)
            if not self._state_matches_patch(state, payload):
                raise AgentCommandError("operator_state_failed")
        except Exception as error:
            if self.operator_lookup(path) is None:
                raise AgentCommandError("operator_state_outcome_unknown") from error
            if not self._restore_operator_state(operator, before):
                raise AgentCommandError("operator_state_rollback_failed") from error
            if isinstance(error, AgentCommandError):
                raise
            raise AgentCommandError("operator_state_failed") from error
        return {
            "operator_path": path,
            "applied_fields": applied_fields,
            "state": state,
        }

    def _apply_operator_state_field(self, operator, field, value):
        descriptor = next(item for item in self.STATE_FIELDS if item[0] == field)
        _, attribute, kind = descriptor
        if kind == "color":
            value = (value["red"], value["green"], value["blue"])
        setattr(operator, attribute, value)

    def _restore_operator_state(self, operator, state):
        try:
            operator.lock = False
            for field, _, _ in self.STATE_FIELDS:
                if field != "lock":
                    self._apply_operator_state_field(operator, field, state[field])
            operator.lock = state["lock"]
            return self._state_matches_patch(self._operator_state(operator), state)
        except Exception:  # noqa: BLE001 - locked runtime can raise td-specific errors
            return False

    @staticmethod
    def _state_matches_patch(state, payload):
        for field, expected in payload.items():
            if field == "operator_path" or expected is None:
                continue
            actual = state[field]
            if field == "color":
                if any(
                    abs(actual[channel] - expected[channel]) > 0.000001
                    for channel in ("red", "green", "blue")
                ):
                    return False
            elif actual != expected:
                return False
        return True

    @classmethod
    def _operator_state(cls, operator):
        state = {}
        converters = {"integer": int, "string": str, "boolean": bool}
        for field, attribute, kind in cls.STATE_FIELDS:
            value = getattr(operator, attribute)
            if kind == "color":
                value = {
                    "red": float(value[0]),
                    "green": float(value[1]),
                    "blue": float(value[2]),
                }
            else:
                value = converters[kind](value)
            state[field] = value
        return state

    def _children(self, payload):
        operator = self._operator(payload)
        children = [self._operator_result(child) for child in operator.children]
        op_type = payload.get("op_type")
        if op_type is not None:
            children = [child for child in children if child["op_type"] == op_type]
        return sorted(children, key=lambda child: child["path"])

    def _connections(self, payload):
        operator = self._operator(payload)
        count = len(self._regular_edges([operator]))
        return self._connector_inventory(
            operator,
            operator.inputConnectors,
            operator.outputConnectors,
            count,
            payload["max_connections"],
        )

    def _hierarchy_connections(self, payload):
        operator = self._operator(payload)
        kind = self._hierarchy_kind(operator)
        edges = self._hierarchy_edges([operator])
        input_connectors = getattr(operator, "inputCOMPConnectors", [])
        for connector in input_connectors:
            if len(connector.connections) > 1:
                raise AgentCommandError("hierarchy_connector_state_ambiguous")
        result = self._connector_inventory(
            operator,
            input_connectors,
            getattr(operator, "outputCOMPConnectors", []),
            len(edges),
            payload["max_connections"],
        )
        result["hierarchy_kind"] = kind
        return result

    @staticmethod
    def _connector_inventory(operator, input_connectors, output_connectors, count, maximum):
        if count > maximum:
            raise AgentCommandError("result_too_large")
        inputs = []
        for connector in input_connectors:
            connection = connector.connections[0] if connector.connections else None
            inputs.append(
                {
                    "input_index": int(connector.index),
                    "description": str(getattr(connector, "description", "") or ""),
                    "connection": (
                        {
                            "source_path": str(connection.owner.path),
                            "output_index": int(connection.index),
                        }
                        if connection is not None
                        else None
                    ),
                }
            )
        outputs = []
        for connector in output_connectors:
            outputs.append(
                {
                    "output_index": int(connector.index),
                    "description": str(getattr(connector, "description", "") or ""),
                    "connections": [
                        {
                            "target_path": str(connection.owner.path),
                            "input_index": int(connection.index),
                        }
                        for connection in connector.connections
                    ],
                }
            )
        return {
            "operator_path": str(operator.path),
            "inputs": inputs,
            "outputs": outputs,
            "connection_count": count,
        }

    def _rename_operator(self, payload):
        operator = self._operator(payload)
        old_path = str(operator.path)
        if old_path == "/":
            raise AgentCommandError("operator_rename_forbidden")
        old_name = str(operator.name)
        new_name = payload["new_name"]
        new_path = old_path.rsplit("/", 1)[0] + "/" + new_name
        collision = self.operator_lookup(new_path)
        if collision is not None and collision is not operator:
            raise AgentCommandError("operator_already_exists")
        try:
            operator.name = new_name
            if (
                str(operator.name) != new_name
                or str(operator.path) != new_path
                or self.operator_lookup(new_path) is not operator
            ):
                raise AgentCommandError("operator_rename_failed")
        except Exception as error:
            try:
                operator.name = old_name
                if str(operator.name) != old_name or str(operator.path) != old_path:
                    raise RuntimeError("rename rollback verification failed")
            except Exception:  # noqa: BLE001 - preserve the uncertain mutation outcome
                raise AgentCommandError("operator_rename_rollback_failed") from error
            if isinstance(error, AgentCommandError):
                raise
            raise AgentCommandError("operator_rename_failed") from error
        return {
            "old_path": old_path,
            "path": new_path,
            "old_name": old_name,
            "name": new_name,
            "renamed": True,
        }

    def _destroy_requested_operator(self, payload):
        operator = self._operator(payload)
        path = str(operator.path)
        self._require_mutable_path(path)
        subtree = self._bounded_subtree(operator, payload["max_operators"])
        if len(subtree) > 1 and not payload["recursive"]:
            raise AgentCommandError("operator_not_empty")
        connections = self._subtree_connections(subtree)
        if connections and not payload["allow_connected"]:
            raise AgentCommandError("operator_connected")
        summary = None
        detached = connections
        if payload.get("inventory") == "summary":
            # A summary reports only the wires that cross the destroyed subtree's boundary.
            detached = self._outside_connections(subtree, connections)
            self._require_summary_boundary(detached)
            summary = self._inventory_summary(subtree, operator)
        try:
            operator.destroy()
        except Exception as error:
            if self.operator_lookup(path) is None:
                raise AgentCommandError("operator_destroy_outcome_unknown") from error
            raise AgentCommandError("operator_destroy_failed") from error
        if self.operator_lookup(path) is not None:
            raise AgentCommandError("operator_destroy_failed")
        return {
            "operator_path": path,
            "operator_count": len(subtree),
            **(summary or {}),
            "detached_connections": detached,
            "destroyed": True,
        }

    def _copy_operator(self, payload):
        source = self.operator_lookup(payload["source_path"])
        target_parent = self.operator_lookup(payload["target_parent_path"])
        if source is None or target_parent is None:
            raise AgentCommandError("operator_not_found")
        self._require_mutable_path(str(source.path))
        self._require_mutable_destination(str(target_parent.path))
        if str(target_parent.family) != "COMP":
            raise AgentCommandError("operator_parent_invalid")
        expected_path = str(target_parent.path).rstrip("/") + "/" + payload["new_name"]
        if self.operator_lookup(expected_path) is not None:
            raise AgentCommandError("operator_already_exists")
        source_subtree = self._bounded_subtree(source, payload["max_operators"])
        if source.docked and not payload["include_docked"]:
            raise AgentCommandError("operator_docked")
        unreplicated = self._boundary_connections(source_subtree)
        summary = payload.get("inventory") == "summary"
        if summary:
            self._require_summary_boundary(unreplicated)
        before = {str(child.path) for child in target_parent.children}
        created = None
        created_roots = []
        try:
            created = target_parent.copy(
                source,
                name=payload["new_name"],
                includeDocked=payload["include_docked"],
            )
            created_roots = [
                child for child in target_parent.children if str(child.path) not in before
            ]
            if (
                str(created.path) != expected_path
                or str(created.name) != payload["new_name"]
                or str(created.OPType) != str(source.OPType)
                or str(created.family) != str(source.family)
            ):
                raise AgentCommandError("operator_copy_failed")
            affected = self._bounded_forest(created_roots, payload["max_operators"])
            if created not in affected:
                raise AgentCommandError("operator_copy_failed")
            if payload.get("node_x") is not None:
                created.nodeX = payload["node_x"]
                if int(created.nodeX) != payload["node_x"]:
                    raise AgentCommandError("operator_copy_failed")
            if payload.get("node_y") is not None:
                created.nodeY = payload["node_y"]
                if int(created.nodeY) != payload["node_y"]:
                    raise AgentCommandError("operator_copy_failed")
        except Exception as error:
            created_roots = [
                child for child in target_parent.children if str(child.path) not in before
            ]
            if created is not None and created not in created_roots:
                created_roots.append(created)
            if not self._rollback_created(created_roots):
                raise AgentCommandError("operator_copy_rollback_failed") from error
            if isinstance(error, AgentCommandError):
                raise
            raise AgentCommandError("operator_copy_failed") from error
        return {
            "source_path": str(source.path),
            **self._operator_result(created),
            "operator_count": len(affected),
            **(self._inventory_summary(affected, created) if summary else {}),
            "include_docked": payload["include_docked"],
            "unreplicated_connections": unreplicated,
        }

    def _move_operator(self, payload):
        source = self.operator_lookup(payload["source_path"])
        if source is None:
            raise AgentCommandError("operator_not_found")
        old_path = str(source.path)
        target_parent_path = payload["target_parent_path"]
        if target_parent_path.startswith(old_path.rstrip("/") + "/"):
            raise AgentCommandError("operator_parent_invalid")
        source_subtree = self._bounded_subtree(source, payload["max_operators"])
        detached = self._boundary_connections(source_subtree)
        if detached and not payload["allow_connected"]:
            raise AgentCommandError("operator_connected")
        summary = payload.get("inventory") == "summary"
        if summary:
            self._require_summary_boundary(detached)
        copied = self._copy_operator(
            {
                "source_path": old_path,
                "target_parent_path": target_parent_path,
                "new_name": payload["new_name"],
                "node_x": payload.get("node_x"),
                "node_y": payload.get("node_y"),
                "include_docked": False,
                "max_operators": payload["max_operators"],
                "inventory": payload.get("inventory", "full"),
            }
        )
        created = self.operator_lookup(copied["path"])
        try:
            source.destroy()
        except Exception as error:
            if self.operator_lookup(old_path) is not None:
                if created is None or not self._rollback_created([created]):
                    raise AgentCommandError("operator_move_rollback_failed") from error
                raise AgentCommandError("operator_move_failed") from error
        if self.operator_lookup(old_path) is not None:
            if created is None or not self._rollback_created([created]):
                raise AgentCommandError("operator_move_rollback_failed")
            raise AgentCommandError("operator_move_failed")
        if self.operator_lookup(copied["path"]) is None:
            raise AgentCommandError("operator_move_outcome_unknown")
        return {
            "old_path": old_path,
            "path": copied["path"],
            "name": copied["name"],
            "op_type": copied["op_type"],
            "family": copied["family"],
            "operator_count": copied["operator_count"],
            **(
                {key: copied[key] for key in ("inventory_sha256", "type_counts")} if summary else {}
            ),
            "detached_connections": detached,
            "identity_preserved": False,
            "moved": True,
        }

    def _import_tox(self, payload):
        if payload.get("trusted") not in (True, 1):
            raise AgentCommandError("tox_trust_required")
        source = self._preflight_tox_file(payload)
        parent = self.operator_lookup(payload["parent_path"])
        if parent is None or str(parent.path) != payload["parent_path"]:
            raise AgentCommandError("operator_not_found")
        if str(parent.family) != "COMP":
            raise AgentCommandError("operator_parent_invalid")
        self._require_tox_parent(str(parent.path))
        destination_path = str(parent.path).rstrip("/") + "/" + payload["target_name"]
        previous = self.operator_lookup(destination_path)
        if previous is not None and not payload.get("replace", False):
            raise AgentCommandError("tox_destination_exists")
        previous_id = None if previous is None else int(previous.id)
        stage = None
        backup_stage = None
        staged_root = None
        backup = None
        previous_manifest = None
        old_destroyed = False
        installed = None
        try:
            stage = self._create_tox_stage(parent, "stage")
            loaded_root = self._load_one_tox_root(stage, source["bytes"])
            staged_root = self._select_tox_root(loaded_root, payload.get("root_child"))
            staged_manifest = self._tox_manifest(
                staged_root, payload["max_operators"], base=loaded_root
            )
            self._require_tox_snapshot(loaded_root, payload["max_operators"])
            self._require_exact_stage_root(stage, loaded_root)
            current = self.operator_lookup(destination_path)
            if previous is None:
                if current is not None:
                    raise AgentCommandError("tox_destination_exists")
            elif current is not previous or int(current.id) != previous_id:
                raise AgentCommandError("tox_import_outcome_unknown")
            if previous is not None:
                previous_manifest = self._tox_manifest(
                    previous, payload["max_operators"], include_linkage=True, subject="destination"
                )
                try:
                    backup = bytearray(previous.saveByteArray())
                    backup_stage = self._create_tox_stage(parent, "backup")
                    restored = self._load_one_tox_root(backup_stage, backup)
                    if (
                        self._tox_manifest(restored, payload["max_operators"], include_linkage=True)
                        != previous_manifest
                    ):
                        raise RuntimeError("backup manifest mismatch")
                    if not self._destroy_exact(backup_stage):
                        raise RuntimeError("backup verification cleanup failed")
                    backup_stage = None
                except Exception as error:
                    if (
                        isinstance(error, AgentCommandError)
                        and error.code == "tox_import_outcome_unknown"
                    ):
                        raise
                    raise AgentCommandError("tox_backup_failed") from error
                previous.destroy()
                old_destroyed = True
                if self.operator_lookup(destination_path) is not None:
                    raise RuntimeError("old destination remained after destroy")
            installed = parent.copy(staged_root, name=payload["target_name"], includeDocked=False)
            if self.operator_lookup(destination_path) is not installed:
                raise RuntimeError("installed identity mismatch")
            installed_manifest = self._tox_manifest(
                installed, payload["max_operators"], subject="installed"
            )
            if installed_manifest != self._manifest_with_root_name(
                staged_manifest, payload["target_name"]
            ):
                raise RuntimeError("installed manifest mismatch")
            self._require_tox_snapshot(installed, payload["max_operators"], subject="installed")
            if self.operator_lookup(destination_path) is not installed:
                raise AgentCommandError("tox_import_outcome_unknown")
            if (
                self._tox_manifest(installed, payload["max_operators"], subject="installed")
                != installed_manifest
            ):
                raise AgentCommandError("tox_import_outcome_unknown")
            if self.operator_lookup(destination_path) is not installed:
                raise AgentCommandError("tox_import_outcome_unknown")
            if not self._destroy_exact(stage):
                raise AgentCommandError("tox_import_outcome_unknown")
            result = {
                "parent_path": str(parent.path),
                "path": str(installed.path),
                "name": str(installed.name),
                "op_type": str(installed.OPType),
                "family": str(installed.family),
                "operator_count": len(installed_manifest),
                **self._tox_inventory_result(installed_manifest, payload.get("inventory", "full")),
                "source_path": source["path"],
                "file_bytes": source["size"],
                "sha256": source["sha256"],
                "trusted": True,
                "replaced": previous is not None,
                "rollback_performed": False,
            }
            if payload.get("root_child") is not None:
                result["root_child"] = payload["root_child"]
            return result
        except Exception as error:
            if old_destroyed:
                try:
                    current = self.operator_lookup(destination_path)
                    if current is not None:
                        current.destroy()
                    restored = parent.loadByteArray(backup, unwired=True, pattern=None)
                    if restored is None:
                        raise RuntimeError("rollback returned no root")
                    restored.name = payload["target_name"]
                    if (
                        self.operator_lookup(destination_path) is not restored
                        or self._tox_manifest(
                            restored, payload["max_operators"], include_linkage=True
                        )
                        != previous_manifest
                    ):
                        raise RuntimeError("rollback verification failed")
                except Exception as rollback_error:
                    if self.operator_lookup(str(parent.path)) is not parent:
                        raise AgentCommandError("tox_import_outcome_unknown") from rollback_error
                    if not self._cleanup_tox_stages(stage, backup_stage):
                        raise AgentCommandError("tox_import_outcome_unknown") from rollback_error
                    raise AgentCommandError("tox_rollback_failed") from rollback_error
                if not self._cleanup_tox_stages(stage, backup_stage):
                    raise AgentCommandError("tox_import_outcome_unknown") from error
                raise AgentCommandError("tox_commit_failed") from error
            if (
                installed is not None
                and self.operator_lookup(destination_path) is installed
                and not self._destroy_exact(installed)
            ):
                raise AgentCommandError("tox_import_outcome_unknown") from error
            if not self._cleanup_tox_stages(stage, backup_stage):
                raise AgentCommandError("tox_import_outcome_unknown") from error
            if isinstance(error, AgentCommandError):
                raise
            raise AgentCommandError("tox_commit_failed") from error

    def _preflight_tox_file(self, payload):
        try:
            requested = Path(payload["tox_path"])
            allowed = Path(payload["allowlist_root"])
            if (
                not requested.is_absolute()
                or not allowed.is_absolute()
                or str(requested).startswith("\\\\")
                or str(allowed).startswith("\\\\")
                or ":" in str(requested)[2:]
                or ":" in str(allowed)[2:]
            ):
                raise ValueError("not absolute")
            requested_stat = requested.lstat()
            allowed_stat = allowed.lstat()
            reparse_flag = getattr(__import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            if (
                not allowed.is_dir()
                or not requested.is_file()
                or requested.suffix.lower() != ".tox"
                or getattr(requested_stat, "st_file_attributes", 0) & reparse_flag
                or getattr(allowed_stat, "st_file_attributes", 0) & reparse_flag
            ):
                raise ValueError("unsupported file kind")
            canonical = requested.resolve(strict=True)
            canonical_root = allowed.resolve(strict=True)
            if canonical.drive.lower() != canonical_root.drive.lower():
                raise ValueError("different drive")
            canonical.relative_to(canonical_root)
            self._reject_reparse_path(canonical_root, canonical, reparse_flag)
            size = int(requested_stat.st_size)
            if size > payload["max_file_bytes"]:
                raise AgentCommandError("tox_file_too_large")
            with canonical.open("rb") as stream:
                content = stream.read(payload["max_file_bytes"] + 1)
            if len(content) > payload["max_file_bytes"]:
                raise AgentCommandError("tox_file_too_large")
            after = canonical.stat()
            identity = (
                requested_stat.st_dev,
                requested_stat.st_ino,
                size,
                requested_stat.st_mtime_ns,
            )
            if identity != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                raise ValueError("file changed")
            return {
                "path": str(canonical),
                "size": size,
                "sha256": hashlib.sha256(content).hexdigest(),
                "identity": identity,
                "bytes": bytearray(content),
            }
        except AgentCommandError:
            raise
        except Exception as error:
            raise AgentCommandError("tox_path_rejected") from error

    @staticmethod
    def _reject_reparse_path(root, path, reparse_flag):
        current = root
        candidates = [root]
        for part in path.relative_to(root).parts:
            current = current / part
            candidates.append(current)
        if any(
            getattr(candidate.lstat(), "st_file_attributes", 0) & reparse_flag
            for candidate in candidates
        ):
            raise ValueError("reparse point")

    def _require_tox_parent(self, path):
        protected = self.protected_path
        if (
            path == "/"
            or protected is not None
            and (
                protected == path
                or protected.startswith(path.rstrip("/") + "/")
                or path.startswith(protected.rstrip("/") + "/")
            )
        ):
            raise AgentCommandError("tox_parent_protected")

    def _create_tox_stage(self, parent, purpose):
        name = "tdcli_tox_" + purpose + "_" + uuid.uuid4().hex[:16]
        path = str(parent.path).rstrip("/") + "/" + name
        if self.operator_lookup(path) is not None:
            raise AgentCommandError("tox_import_outcome_unknown")
        try:
            stage = parent.create("baseCOMP", name)
        except Exception as error:
            raise AgentCommandError("tox_load_failed") from error
        if self.operator_lookup(path) is not stage or list(stage.children):
            raise AgentCommandError("tox_import_outcome_unknown")
        return stage

    def _load_one_tox_root(self, stage, source):
        before = {int(child.id) for child in stage.children}
        try:
            root = stage.loadByteArray(source, unwired=True, pattern=None)
        except Exception as error:
            raise AgentCommandError("tox_load_failed") from error
        created = [child for child in stage.children if int(child.id) not in before]
        if (
            root is None
            or len(created) != 1
            or created[0] is not root
            or str(root.family) != "COMP"
            or self.operator_lookup(str(root.path)) is not root
        ):
            raise AgentCommandError("tox_load_failed")
        return root

    def _require_exact_stage_root(self, stage, root):
        children = list(stage.children)
        if len(children) != 1 or children[0] is not root:
            raise AgentCommandError(
                "tox_verification_failed", {"check": "load_shape", "subject": "source"}
            )

    @staticmethod
    def _select_tox_root(loaded_root, root_child):
        """Return the loaded root, or its named direct child COMP as a Palette drag does."""
        if root_child is None:
            return loaded_root
        matches = [child for child in loaded_root.children if str(child.name) == root_child]
        if len(matches) != 1 or str(matches[0].family) != "COMP":
            raise AgentCommandError(
                "tox_verification_failed",
                {"check": "root_child", "subject": "source", "relative_path": root_child},
            )
        return matches[0]

    @staticmethod
    def _tox_failure(check, base, operator=None, *, subject="source", **facts):
        """Describe a failed check; ``relative_path`` is relative to ``base``.

        ``subject`` is ``source`` (the loaded TOX, relative to its root), ``destination``
        (the existing target being replaced), or ``installed`` (the copy just made).
        """
        details = {"check": check, "subject": subject}
        if operator is not None:
            prefix = str(base.path).rstrip("/")
            path = str(operator.path)
            relative = "." if operator is base else path[len(prefix) + 1 :]
            details["relative_path"] = relative[:512]
            details["op_type"] = str(operator.OPType)[:128]
        details.update(facts)
        return AgentCommandError("tox_verification_failed", details)

    @staticmethod
    def _tox_inventory_result(manifest, mode):
        if mode == "full":
            return {"inventory": manifest}
        canonical = json.dumps(manifest, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        counts = {}
        for row in manifest:
            counts[row["op_type"]] = counts.get(row["op_type"], 0) + 1
        return {
            "inventory_sha256": hashlib.sha256(canonical.encode("ascii")).hexdigest(),
            "type_counts": dict(sorted(counts.items())),
        }

    def _tox_manifest(self, root, maximum, include_linkage=False, subject="source", base=None):
        base = root if base is None else base
        try:
            operators = self._bounded_subtree(root, maximum)
            prefix = str(root.path).rstrip("/")
            rows = []
            for operator in operators:
                path = str(operator.path)
                if operator is not root and not path.startswith(prefix + "/"):
                    raise self._tox_failure("load_shape", base, subject=subject)
                op_type = str(operator.OPType)
                entry = self.operator_catalog.entries.get(op_type)
                if entry is None or entry.get("status") not in {"supported", "conditional"}:
                    raise self._tox_failure("operator_type", base, operator, subject=subject)
                relative = "." if operator is root else path[len(prefix) + 1 :]
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", str(operator.name)) is None:
                    raise self._tox_failure("operator_name", base, operator, subject=subject)
                row = {
                    "relative_path": relative,
                    "name": str(operator.name),
                    "op_type": op_type,
                    "family": str(operator.family),
                }
                if include_linkage and str(operator.family) == "COMP":
                    parameters = getattr(operator, "par", None)
                    row["linkage"] = {
                        "externaltox": self._tox_parameter(parameters, "externaltox", ""),
                        "enableexternaltox": bool(
                            self._tox_parameter(parameters, "enableexternaltox", False)
                        ),
                        "savebackup": bool(self._tox_parameter(parameters, "savebackup", False)),
                        "subcompname": self._tox_parameter(parameters, "subcompname", ""),
                        "relpath": self._tox_parameter(parameters, "relpath", "inherit"),
                    }
                rows.append(row)
            rows.sort(key=lambda row: row["relative_path"])
            if any(
                self.operator_lookup(str(operator.path)) is not operator for operator in operators
            ):
                raise AgentCommandError("tox_import_outcome_unknown")
            return rows
        except AgentCommandError as error:
            if error.code == "result_too_large":
                raise self._tox_failure(
                    "operator_limit", base, subject=subject, limit=maximum
                ) from error
            raise
        except Exception as error:
            raise self._tox_failure("inspection", base, subject=subject) from error

    @staticmethod
    def _tox_parameter(parameters, name, default):
        parameter = getattr(parameters, name, None)
        return default if parameter is None else parameter.eval()

    @staticmethod
    def _manifest_with_root_name(manifest, name):
        return [
            {**row, "name": name} if row["relative_path"] == "." else dict(row) for row in manifest
        ]

    def _require_tox_snapshot(self, root, maximum, subject="source"):
        """Reject external TOX linkage and packed files anywhere beneath ``root``.

        A COMP links an external file only through ``externaltox`` (and ``subcompname``
        selects inside it). Either is linkage when its value is non-empty, or when it is
        driven by an expression, export, or bind (or keeps one), since it can become
        non-empty later. ``enableexternaltox`` defaults to on in TouchDesigner 2025 and is
        inert without a path, so it is not linkage.
        """
        try:
            operators = self._bounded_subtree(root, maximum)
        except AgentCommandError as error:
            if error.code == "result_too_large":
                raise self._tox_failure(
                    "operator_limit", root, subject=subject, limit=maximum
                ) from error
            raise
        except Exception as error:
            raise self._tox_failure("inspection", root, subject=subject) from error
        for operator in operators:
            try:
                if str(operator.family) != "COMP":
                    continue
                parameters = getattr(operator, "par", None)
                linked = None
                for parameter_name in ("externaltox", "subcompname"):
                    parameter = getattr(parameters, parameter_name, None)
                    if parameter is None:
                        continue
                    mode = (
                        self._parameter_mode(parameter)
                        if hasattr(parameter, "mode")
                        else "constant"
                    )
                    if (
                        mode != "constant"
                        or str(getattr(parameter, "expr", "") or "")
                        or str(getattr(parameter, "bindExpr", "") or "")
                        or str(parameter.eval() or "")
                    ):
                        linked = (parameter_name, mode)
                        break
                vfs = getattr(operator, "vfs", None)
                packed = vfs is not None and len(vfs) != 0
            except Exception as error:
                raise self._tox_failure("inspection", root, operator, subject=subject) from error
            if linked is not None:
                raise self._tox_failure(
                    "external_tox",
                    root,
                    operator,
                    subject=subject,
                    parameter=linked[0],
                    mode=linked[1],
                )
            if packed:
                raise self._tox_failure("vfs", root, operator, subject=subject)

    def _destroy_exact(self, operator):
        path = str(operator.path)
        try:
            operator.destroy()
        except Exception:  # noqa: BLE001 - TouchDesigner raises tdError subclasses
            return False
        return self.operator_lookup(path) is None

    def _cleanup_tox_stages(self, stage, backup_stage):
        stage_clean = stage is None or self._destroy_exact(stage)
        backup_clean = backup_stage is None or self._destroy_exact(backup_stage)
        return stage_clean and backup_clean

    def _require_mutable_path(self, path):
        if path == "/":
            raise AgentCommandError("operator_mutation_forbidden")
        protected = self.protected_path
        if protected is not None and (
            protected == path
            or protected.startswith(path + "/")
            or path.startswith(protected + "/")
        ):
            raise AgentCommandError("operator_mutation_forbidden")

    def _require_mutable_destination(self, path):
        protected = self.protected_path
        if protected is not None and (path == protected or path.startswith(protected + "/")):
            raise AgentCommandError("operator_mutation_forbidden")

    @staticmethod
    def _bounded_subtree(root, maximum):
        rows = []
        queue = [root]
        while queue:
            operator = queue.pop(0)
            if len(rows) >= maximum:
                raise AgentCommandError("result_too_large")
            rows.append(operator)
            queue.extend(list(getattr(operator, "children", [])))
        return rows

    @classmethod
    def _bounded_forest(cls, roots, maximum):
        rows = []
        for root in roots:
            remaining = maximum - len(rows)
            if remaining <= 0:
                raise AgentCommandError("result_too_large")
            rows.extend(cls._bounded_subtree(root, remaining))
        return rows

    @classmethod
    def _subtree_connections(cls, subtree):
        edges = cls._regular_edges(subtree)
        edges.update(cls._hierarchy_edges(subtree))
        rows = []
        for kind, source_path, output_index, target_path, input_index in sorted(edges):
            row = {
                "source_path": source_path,
                "output_index": output_index,
                "target_path": target_path,
                "input_index": input_index,
            }
            if kind == "hierarchy":
                row["connection_kind"] = "hierarchy"
            rows.append(row)
        return rows

    @staticmethod
    def _regular_edges(subtree):
        return OperatorControl._connector_edges(
            subtree, "inputConnectors", "outputConnectors", "regular"
        )

    @staticmethod
    def _hierarchy_edges(subtree):
        return OperatorControl._connector_edges(
            subtree, "inputCOMPConnectors", "outputCOMPConnectors", "hierarchy"
        )

    @staticmethod
    def _connector_edges(subtree, input_attribute, output_attribute, kind):
        edges = set()
        for operator in subtree:
            for connector in getattr(operator, input_attribute, []):
                for connection in connector.connections:
                    edges.add(
                        (
                            kind,
                            str(connection.owner.path),
                            int(connection.index),
                            str(operator.path),
                            int(connector.index),
                        )
                    )
            for connector in getattr(operator, output_attribute, []):
                for connection in connector.connections:
                    edges.add(
                        (
                            kind,
                            str(operator.path),
                            int(connector.index),
                            str(connection.owner.path),
                            int(connection.index),
                        )
                    )
        return edges

    @classmethod
    def _boundary_connections(cls, subtree):
        return cls._outside_connections(subtree, cls._subtree_connections(subtree))

    @staticmethod
    def _outside_connections(subtree, connections):
        paths = {str(operator.path) for operator in subtree}
        return [
            edge
            for edge in connections
            if (edge["source_path"] in paths) != (edge["target_path"] in paths)
        ]

    def _require_summary_boundary(self, connections):
        # A summary lists boundary connections in full, so it must fit before anything changes.
        if len(connections) > self.MAX_SUMMARY_BOUNDARY_CONNECTIONS:
            raise AgentCommandError("result_too_large")

    @staticmethod
    def _inventory_summary(operators, root):
        """Digest the affected Operators by path relative to the root's parent and type."""
        prefix = str(root.path).rsplit("/", 1)[0] + "/"
        rows = sorted(
            (str(operator.path)[len(prefix) :], str(operator.OPType)) for operator in operators
        )
        inventory = [{"path": path, "op_type": op_type} for path, op_type in rows]
        canonical = json.dumps(inventory, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        counts = collections.Counter(row["op_type"] for row in inventory)
        return {
            "inventory_sha256": hashlib.sha256(canonical.encode("ascii")).hexdigest(),
            "type_counts": dict(sorted(counts.items())),
        }

    def _rollback_created(self, roots):
        paths = [str(root.path) for root in roots]
        for root in reversed(roots):
            self._destroy_operator(root)
        return all(self.operator_lookup(path) is None for path in paths)

    def _parameter_for_payload(self, payload):
        operator = self._operator(payload)
        parameter = self._parameter(operator, payload["parameter"])
        return operator, parameter

    def _get_parameter(self, payload):
        operator, parameter = self._parameter_for_payload(payload)
        self._preflight_parameter("parameters.get", operator, payload, parameter)
        return self._parameter_result(operator, payload["parameter"], parameter)

    def _pulse_parameter(self, payload):
        operator, parameter = self._parameter_for_payload(payload)
        self._preflight_parameter("parameters.pulse", operator, payload, parameter)
        parameter.pulse()
        return {
            "operator_path": str(operator.path),
            "parameter": payload["parameter"],
            "pulsed": True,
        }

    def _list_parameters(self, payload):
        operator = self._operator(payload)
        builtin = list(getattr(operator, "builtinPars", []))
        custom = list(getattr(operator, "customPars", []))
        builtin_ids = {id(parameter) for parameter in builtin}
        custom_ids = {id(parameter) for parameter in custom}
        selected = builtin + custom
        names = payload.get("names")
        if names is not None:
            by_name = {str(parameter.name): parameter for parameter in selected}
            if any(name not in by_name for name in names):
                raise AgentCommandError("parameter_not_found")
            selected = [by_name[name] for name in dict.fromkeys(names)]
        non_default_only = payload.get("non_default_only", False)
        if non_default_only:
            # TouchDesigner's isDefault covers value, mode, and expression, so parameters whose
            # default is an expression (rate = me.time.rate) stay out. Without a reliable
            # isDefault the parameter is kept rather than silently dropped.
            selected = [
                parameter
                for parameter in selected
                if getattr(parameter, "isDefault", False) is not True
            ]
        include_values = non_default_only or payload.get("include_values", False)
        include_menu_options = payload.get("include_menu_options", True)
        parameters = []
        for parameter in selected:
            item = self._parameter_metadata(
                parameter,
                builtin=id(parameter) in builtin_ids,
                custom=id(parameter) in custom_ids,
            )
            if not include_menu_options:
                item["menu_names"] = item["menu_labels"] = None
            if include_values:
                item["value"] = self._listed_parameter_value(operator, parameter)
            parameters.append(item)
        return {
            "operator_path": str(operator.path),
            **({} if include_menu_options else {"include_menu_options": False}),
            "parameters": sorted(parameters, key=lambda item: item["name"]),
        }

    @classmethod
    def _listed_parameter_value(cls, operator, parameter):
        # One unreadable value must not hide the rest of the list.
        try:
            value = cls._parameter_result(operator, str(parameter.name), parameter)
        except AgentCommandError:
            return {
                "mode": cls._parameter_mode(parameter),
                "value": None,
                "value_type": "unknown",
                "source": None,
                "unsupported_reason": "value_unavailable",
            }
        del value["operator_path"], value["parameter"]
        return value

    @classmethod
    def _parameter_metadata(cls, parameter, *, builtin, custom):
        value_kind = cls._parameter_value_kind(parameter)
        read_only = bool(getattr(parameter, "readOnly", False))
        enabled = bool(getattr(parameter, "enable", True))
        hidden = bool(getattr(parameter, "hidden", False))
        page = getattr(parameter, "page", None)
        internal = hasattr(parameter, "page") and page is None
        writable = not read_only and enabled and not hidden and not internal
        constant_supported = writable and value_kind in {
            "boolean",
            "integer",
            "number",
            "string",
            "menu",
            "operator",
            "multi_operator",
        }
        expression_supported = constant_supported
        pulse_supported = writable and value_kind == "pulse"
        menu = value_kind == "menu"
        expression_source = getattr(parameter, "expr", None)
        return {
            "name": str(parameter.name),
            "label": str(parameter.label),
            "page": str(page.name) if page is not None else None,
            "style": str(parameter.style),
            "builtin": bool(builtin),
            "custom": bool(custom),
            "hidden": hidden,
            "enabled": enabled,
            "read_only": read_only,
            "mode": cls._parameter_mode(parameter),
            "value_kind": value_kind,
            "constant_supported": constant_supported,
            "expression_supported": expression_supported,
            "pulse_supported": pulse_supported,
            "export_supported": writable and value_kind in {"boolean", "integer", "number"},
            "bind_supported": writable
            and value_kind not in {"pulse", "python", "sequence", "unknown"},
            "unsupported_reason": cls._parameter_unsupported_reason(
                value_kind,
                read_only=read_only,
                enabled=enabled,
                hidden=hidden,
                internal=internal,
            ),
            "sequence": cls._parameter_sequence_identity(parameter),
            "source": cls._parameter_source(parameter, cls._parameter_mode(parameter)),
            "bounds": cls._parameter_bounds(parameter, value_kind),
            "max_operator_paths": cls.MAX_MULTI_OP_PATHS
            if value_kind == "multi_operator"
            else None,
            "expression": {
                "supported": expression_supported,
                "source": str(expression_source)
                if expression_supported and expression_source not in (None, "")
                else None,
            },
            "menu_names": [str(value) for value in (getattr(parameter, "menuNames", None) or [])]
            if menu
            else None,
            "menu_labels": [str(value) for value in (getattr(parameter, "menuLabels", None) or [])]
            if menu
            else None,
        }

    @staticmethod
    def _parameter_bounds(parameter, value_kind):
        if value_kind not in {"integer", "number"}:
            return None
        return {
            "minimum": float(getattr(parameter, "min", 0)),
            "maximum": float(getattr(parameter, "max", 1)),
            "clamp_min": bool(getattr(parameter, "clampMin", False)),
            "clamp_max": bool(getattr(parameter, "clampMax", False)),
            "normal_minimum": float(getattr(parameter, "normMin", 0)),
            "normal_maximum": float(getattr(parameter, "normMax", 1)),
        }

    @staticmethod
    def _parameter_unsupported_reason(value_kind, *, read_only, enabled, hidden, internal):
        if hidden:
            return "obsolete"
        if read_only:
            return "read_only"
        if not enabled:
            return "disabled"
        if internal:
            return "internal"
        if value_kind in {"python", "sequence", "unknown"}:
            return "opaque_or_structural"
        return None

    @staticmethod
    def _parameter_sequence_identity(parameter):
        sequence = getattr(parameter, "sequence", None)
        block = getattr(parameter, "sequenceBlock", None)
        if sequence is None:
            return None
        return {
            "name": str(sequence.name),
            "block_index": int(block.index) if block is not None else None,
        }

    def _get_parameter_sequence(self, payload):
        operator = self._operator(payload)
        sequence = self._sequence(operator, payload["sequence"])
        return self._sequence_result(
            operator,
            sequence,
            max_blocks=payload.get("max_blocks", self.MAX_SEQUENCE_BLOCKS),
            max_parameters=payload.get("max_parameters", self.MAX_SEQUENCE_PARAMETERS),
        )

    def _replace_parameter_sequence(self, payload):
        operator = self._operator(payload)
        operator_path = str(operator.path)
        sequence = self._sequence(operator, payload["sequence"])
        before = self._sequence_result(operator, sequence)
        self._preflight_sequence_replace(operator, sequence, payload["blocks"], before)
        try:
            self._apply_sequence_blocks(sequence, payload["blocks"])
            result = self._sequence_result(operator, sequence)
            if result["blocks"] != payload["blocks"]:
                raise RuntimeError("sequence readback mismatch")
            return result
        except Exception as error:
            try:
                current_operator = self.operator_lookup(operator_path)
                if current_operator is None:
                    raise AgentCommandError("parameter_sequence_not_found")
                current = self._sequence(current_operator, payload["sequence"])
                self._apply_sequence_blocks(current, before["blocks"])
                if self._sequence_result(current_operator, current)["blocks"] != before["blocks"]:
                    raise RuntimeError("sequence rollback mismatch")
            except AgentCommandError as rollback_error:
                if rollback_error.code in {"operator_not_found", "parameter_sequence_not_found"}:
                    raise AgentCommandError("parameter_sequence_outcome_unknown") from error
                raise AgentCommandError("parameter_sequence_rollback_failed") from rollback_error
            except Exception as rollback_error:
                raise AgentCommandError("parameter_sequence_rollback_failed") from rollback_error
            raise AgentCommandError("parameter_sequence_write_failed") from error

    @staticmethod
    def _sequence(operator, name):
        collection = getattr(operator, "seq", None)
        try:
            sequence = collection[name] if collection is not None else None
        except Exception:  # noqa: BLE001 - TD collections may raise tdError subclasses
            sequence = getattr(collection, name, None)
        if sequence is None:
            raise AgentCommandError("parameter_sequence_not_found")
        return sequence

    @classmethod
    def _sequence_result(cls, operator, sequence, max_blocks=None, max_parameters=None):
        max_blocks = cls.MAX_SEQUENCE_BLOCKS if max_blocks is None else max_blocks
        max_parameters = cls.MAX_SEQUENCE_PARAMETERS if max_parameters is None else max_parameters
        if len(sequence.blocks) > max_blocks:
            raise AgentCommandError("parameter_sequence_too_large")
        blocks = []
        for block in list(sequence.blocks):
            parameters = []
            seen_names = set()
            for group in list(block):
                for parameter in list(group):
                    # Built-in compound groups (Constant CHOP) can be yielded twice.
                    # Parameter names identify the same Par within this Operator.
                    if str(parameter.name) in seen_names:
                        continue
                    seen_names.add(str(parameter.name))
                    if bool(getattr(parameter, "isSequence", False)):
                        continue
                    if getattr(block, "namePar", None) is not None and parameter.isSamePar(
                        block.namePar
                    ):
                        continue
                    item = cls._parameter_result(operator, str(parameter.name), parameter)
                    prefix = f"{sequence.name}{int(block.index)}"
                    local_name = str(parameter.name).removeprefix(prefix)
                    descriptor = {
                        "parameter": local_name,
                        "mode": item["mode"],
                        "value": item["value"]
                        if item["mode"] in {"constant", "expression"}
                        else None,
                    }
                    if item["source"] is not None:
                        descriptor["source"] = item["source"]
                    parameters.append(descriptor)
                    if len(parameters) > max_parameters:
                        raise AgentCommandError("parameter_sequence_too_large")
            blocks.append(
                {
                    "name": str(block.name)
                    if getattr(block, "namePar", None) is not None
                    else None,
                    "parameters": parameters,
                }
            )
        return {
            "operator_path": str(operator.path),
            "sequence": str(sequence.name),
            "block_size": int(sequence.blockSize),
            "max_blocks": int(sequence.maxBlocks) if sequence.maxBlocks is not None else None,
            "blocks": blocks,
        }

    def _preflight_sequence_replace(self, operator, sequence, blocks, before):
        if len(blocks) > self.MAX_SEQUENCE_BLOCKS:
            raise AgentCommandError("parameter_sequence_too_large")
        if sequence.maxBlocks is not None and len(blocks) > int(sequence.maxBlocks):
            raise AgentCommandError("parameter_sequence_too_large")
        if blocks and not sequence.blocks:
            raise AgentCommandError("parameter_sequence_not_writable")
        template = before["blocks"][0] if before["blocks"] else None
        expected_names = (
            [item["parameter"] for item in template["parameters"]] if template is not None else []
        )
        for block_index, block_input in enumerate(blocks):
            template_block = (
                sequence.blocks[block_index]
                if block_index < len(sequence.blocks)
                else sequence.blocks[0]
            )
            names = [item["parameter"] for item in block_input["parameters"]]
            if names != expected_names or len(names) > self.MAX_SEQUENCE_PARAMETERS:
                raise AgentCommandError("parameter_sequence_shape_invalid")
            if (
                block_input.get("name") is not None
                and getattr(template_block, "namePar", None) is None
            ):
                raise AgentCommandError("parameter_sequence_shape_invalid")
            for item in block_input["parameters"]:
                try:
                    parameter = template_block.par[item["parameter"]]
                except Exception as error:
                    raise AgentCommandError("parameter_not_found") from error
                parameter_payload = {
                    "operator_path": str(operator.path),
                    "parameter": str(parameter.name),
                    "mode": item["mode"],
                    "value": item.get("value"),
                }
                if item.get("source") is not None:
                    parameter_payload["source"] = item["source"]
                self._preflight_parameter("parameters.set", operator, parameter_payload, parameter)

    def _apply_sequence_blocks(self, sequence, blocks):
        if len(blocks) > self.MAX_SEQUENCE_BLOCKS:
            raise AgentCommandError("parameter_sequence_too_large")
        sequence.numBlocks = len(blocks)
        if int(sequence.numBlocks) != len(blocks):
            raise RuntimeError("sequence block count rejected")
        for index, block_input in enumerate(blocks):
            block = sequence.blocks[index]
            if block_input.get("name") is not None:
                block.name = block_input["name"]
            for item in block_input["parameters"]:
                try:
                    parameter = block.par[item["parameter"]]
                except Exception as error:
                    raise AgentCommandError("parameter_not_found") from error
                payload = {
                    "operator_path": str(sequence.owner.path),
                    "parameter": str(parameter.name),
                    "mode": item["mode"],
                    "value": item.get("value"),
                }
                if item.get("source") is not None:
                    payload["source"] = item["source"]
                self._set_parameter(payload)

    @staticmethod
    def _parameter_mode(parameter):
        mode = str(parameter.mode).lower()
        for known in ("expression", "export", "bind"):
            if known in mode:
                return known
        return "constant"

    @staticmethod
    def _parameter_value_kind(parameter):
        style = str(getattr(parameter, "style", "")).lower()
        if bool(getattr(parameter, "isSequence", False)):
            return "sequence"
        if bool(getattr(parameter, "isPython", False)):
            return "python"
        if bool(getattr(parameter, "isOP", False)):
            return "multi_operator" if "multi" in style else "operator"
        style_kinds = {
            "str": "string",
            "file": "string",
            "filesave": "string",
            "folder": "string",
            "header": "string",
            "float": "number",
            "rgba": "number",
            "uvw": "number",
            "wh": "number",
            "xyzw": "number",
            "int": "integer",
            "toggle": "boolean",
            "momentary": "boolean",
            "pulse": "pulse",
            "menu": "menu",
            "strmenu": "string",
            "python": "python",
            "sequence": "sequence",
            "object": "operator",
            "sop": "operator",
            "pop": "operator",
            "mat": "operator",
            "chop": "operator",
            "top": "operator",
            "dat": "operator",
            "panelcomp": "operator",
            "comp": "operator",
            "op": "operator",
            "topmulti": "multi_operator",
        }
        if style in style_kinds:
            return style_kinds[style]
        checks = (
            ("isPulse", "pulse"),
            ("isMenu", "menu"),
            ("isMomentary", "boolean"),
            ("isToggle", "boolean"),
            ("isInt", "integer"),
            ("isFloat", "number"),
            ("isNumber", "number"),
            ("isString", "string"),
        )
        return next(
            (kind for attribute, kind in checks if bool(getattr(parameter, attribute, False))),
            "unknown",
        )

    def preflight(self, command):
        name = command["name"]
        payload = command["input"]
        operator = self.operator_lookup(payload["operator_path"])
        if operator is None or str(operator.path) != payload["operator_path"]:
            raise AgentCommandError("operator_not_found")
        if name.startswith("parameters.") and "parameter" in payload:
            parameter = self._parameter(operator, payload["parameter"])
            self._preflight_parameter(name, operator, payload, parameter)
        if name == "parameters.sequence.get":
            self._get_parameter_sequence(payload)

    def _create_operator(self, payload):
        catalog_status = self.operator_catalog.require_creatable(
            payload["op_type"], payload.get("allow_conditional", False)
        )
        parent = self.operator_lookup(payload["parent_path"])
        if parent is None:
            raise AgentCommandError("operator_not_found")
        if str(parent.family) != "COMP":
            raise AgentCommandError("operator_parent_invalid")
        expected_path = str(parent.path).rstrip("/") + "/" + payload["name"]
        if self.operator_lookup(expected_path) is not None:
            raise AgentCommandError("operator_already_exists")
        created = None
        try:
            created = parent.create(payload["op_type"], payload["name"])
            if str(created.path) != expected_path or str(created.name) != payload["name"]:
                raise AgentCommandError("operator_create_failed")
            created.nodeX = payload["node_x"]
            created.nodeY = payload["node_y"]
        except AgentCommandError:
            self._destroy_operator(created)
            raise
        except Exception:  # noqa: BLE001 - TouchDesigner raises tdError subclasses
            self._destroy_operator(created)
            raise AgentCommandError("operator_create_failed")
        return {**self._operator_result(created), "catalog_status": catalog_status}

    @staticmethod
    def _destroy_operator(operator):
        if operator is None:
            return
        try:
            operator.destroy()
        except Exception:  # noqa: BLE001, S110 - rollback is best effort
            pass

    def _connect_operators(self, payload):
        source, target, output_index, input_index = self._connector_endpoints(payload)
        source_connector = source.outputConnectors[output_index]
        target_connector = target.inputConnectors[input_index]
        replace = payload.get("replace", False)
        previous = target_connector.connections[0] if target_connector.connections else None
        previous_connection = (
            {"source_path": str(previous.owner.path), "output_index": int(previous.index)}
            if previous is not None
            else None
        )
        if previous is not None and not replace:
            raise AgentCommandError("connector_occupied")
        if previous is not None and self._connection_matches(previous, source, output_index):
            return {
                "source_path": str(source.path),
                "target_path": str(target.path),
                "output_index": output_index,
                "input_index": input_index,
                "connected": True,
                "replaced": False,
                "previous_connection": previous_connection,
            }
        try:
            if previous is not None:
                target_connector.connect(source_connector)
            else:
                source_connector.connect(target_connector)
            if not any(
                self._connection_matches(connection, source, output_index)
                for connection in target_connector.connections
            ):
                raise RuntimeError("connection verification failed")
        except Exception as error:
            self._disconnect_connector(target_connector)
            if previous is not None:
                try:
                    previous_source = previous.owner.outputConnectors[int(previous.index)]
                    target_connector.connect(previous_source)
                    if not any(
                        self._connection_matches(connection, previous.owner, int(previous.index))
                        for connection in target_connector.connections
                    ):
                        raise RuntimeError("replace rollback verification failed")
                except Exception:  # noqa: BLE001 - uncertain graph mutation outcome
                    raise AgentCommandError("connector_replace_rollback_failed") from error
                raise AgentCommandError("connector_replace_failed") from error
            raise AgentCommandError("connector_connect_failed") from error
        return {
            "source_path": str(source.path),
            "target_path": str(target.path),
            "output_index": output_index,
            "input_index": input_index,
            "connected": True,
            "replaced": previous is not None,
            "previous_connection": previous_connection,
        }

    def _disconnect_operators(self, payload):
        source, target, output_index, input_index = self._connector_endpoints(payload)
        target_connector = target.inputConnectors[input_index]
        if not any(
            self._connection_matches(connection, source, output_index)
            for connection in target_connector.connections
        ):
            raise AgentCommandError("connection_not_found")
        try:
            target_connector.disconnect()
        except Exception as error:
            raise AgentCommandError("connector_disconnect_failed") from error
        if any(
            self._connection_matches(connection, source, output_index)
            for connection in target_connector.connections
        ):
            raise AgentCommandError("connector_disconnect_failed")
        return {
            "source_path": str(source.path),
            "target_path": str(target.path),
            "output_index": output_index,
            "input_index": input_index,
            "disconnected": True,
        }

    def _connect_hierarchy(self, payload):
        source, target, output_index, input_index = self._hierarchy_endpoints(payload)
        if self._hierarchy_reachable(target, source):
            raise AgentCommandError("hierarchy_cycle")
        source_connector = source.outputCOMPConnectors[output_index]
        target_connector = target.inputCOMPConnectors[input_index]
        if len(target_connector.connections) > 1:
            raise AgentCommandError("hierarchy_connector_state_ambiguous")
        previous = target_connector.connections[0] if target_connector.connections else None
        previous_connection = (
            {"source_path": str(previous.owner.path), "output_index": int(previous.index)}
            if previous is not None
            else None
        )
        if previous is not None and self._connection_matches(previous, source, output_index):
            if not self._hierarchy_identity_current(source, target):
                raise AgentCommandError("hierarchy_connector_outcome_unknown")
            if not self._hierarchy_edge_matches(source_connector, target, input_index):
                raise AgentCommandError("hierarchy_connector_state_ambiguous")
            return {
                "source_path": str(source.path),
                "target_path": str(target.path),
                "output_index": output_index,
                "input_index": input_index,
                "connected": True,
                "replaced": False,
                "previous_connection": previous_connection,
            }
        if previous is not None and not payload.get("replace", False):
            raise AgentCommandError("hierarchy_connector_occupied")
        try:
            source_connector.connect(target_connector)
            if not self._hierarchy_identity_current(source, target):
                raise AgentCommandError("hierarchy_connector_outcome_unknown")
            if not self._hierarchy_connection_verified(source, target, output_index, input_index):
                raise RuntimeError("hierarchy connection verification failed")
        except Exception as error:
            if not self._hierarchy_identity_current(source, target):
                raise AgentCommandError("hierarchy_connector_outcome_unknown") from error
            self._disconnect_connector(target_connector)
            if previous is not None:
                try:
                    previous_source = self.operator_lookup(str(previous.owner.path))
                    if previous_source is not previous.owner:
                        raise AgentCommandError("hierarchy_connector_outcome_unknown")
                    previous_output = previous_source.outputCOMPConnectors[int(previous.index)]
                    previous_output.connect(target_connector)
                    if not self._hierarchy_connection_verified(
                        previous_source, target, int(previous.index), input_index
                    ):
                        raise RuntimeError("hierarchy rollback verification failed")
                except AgentCommandError:
                    raise
                except Exception:  # noqa: BLE001 - uncertain hierarchy mutation outcome
                    raise AgentCommandError(
                        "hierarchy_connector_replace_rollback_failed"
                    ) from error
                raise AgentCommandError("hierarchy_connector_replace_failed") from error
            if target_connector.connections or self._hierarchy_edge_matches(
                source_connector, target, input_index
            ):
                raise AgentCommandError("hierarchy_connector_outcome_unknown") from error
            raise AgentCommandError("hierarchy_connector_connect_failed") from error
        return {
            "source_path": str(source.path),
            "target_path": str(target.path),
            "output_index": output_index,
            "input_index": input_index,
            "connected": True,
            "replaced": previous is not None,
            "previous_connection": previous_connection,
        }

    def _disconnect_hierarchy(self, payload):
        source, target, output_index, input_index = self._hierarchy_endpoints(payload)
        source_connector = source.outputCOMPConnectors[output_index]
        target_connector = target.inputCOMPConnectors[input_index]
        if not self._hierarchy_connection_verified(source, target, output_index, input_index):
            raise AgentCommandError("hierarchy_connection_not_found")
        try:
            target_connector.disconnect()
        except Exception as error:
            if not self._hierarchy_identity_current(source, target):
                raise AgentCommandError("hierarchy_connector_outcome_unknown") from error
            raise AgentCommandError("hierarchy_connector_disconnect_failed") from error
        if not self._hierarchy_identity_current(source, target):
            raise AgentCommandError("hierarchy_connector_outcome_unknown")
        if target_connector.connections or self._hierarchy_edge_matches(
            source_connector, target, input_index
        ):
            raise AgentCommandError("hierarchy_connector_disconnect_failed")
        return {**payload, "disconnected": True}

    def _hierarchy_endpoints(self, payload):
        source = self.operator_lookup(payload["source_path"])
        target = self.operator_lookup(payload["target_path"])
        if (
            source is None
            or target is None
            or str(source.path) != payload["source_path"]
            or str(target.path) != payload["target_path"]
        ):
            raise AgentCommandError("operator_not_found")
        self._require_mutable_path(str(source.path))
        self._require_mutable_path(str(target.path))
        source_kind = self._hierarchy_kind(source)
        target_kind = self._hierarchy_kind(target)
        if source_kind == "unsupported" or target_kind == "unsupported":
            raise AgentCommandError("hierarchy_kind_unsupported")
        if source_kind != target_kind:
            raise AgentCommandError("hierarchy_kind_mismatch")
        if str(source.parent().path) != str(target.parent().path):
            raise AgentCommandError("hierarchy_parent_mismatch")
        output_index = payload["output_index"]
        input_index = payload["input_index"]
        if output_index >= len(source.outputCOMPConnectors) or input_index >= len(
            target.inputCOMPConnectors
        ):
            raise AgentCommandError("hierarchy_connector_not_found")
        return source, target, output_index, input_index

    def _hierarchy_reachable(self, start, desired):
        queue = [start]
        visited = set()
        while queue:
            operator = queue.pop(0)
            path = str(operator.path)
            if path in visited:
                continue
            visited.add(path)
            if len(visited) > self.MAX_HIERARCHY_TRAVERSAL:
                raise AgentCommandError("result_too_large")
            if path == str(desired.path):
                return True
            for connector in getattr(operator, "outputCOMPConnectors", []):
                queue.extend(connection.owner for connection in connector.connections)
        return False

    @staticmethod
    def _hierarchy_kind(operator):
        if str(getattr(operator, "family", "")) != "COMP":
            raise AgentCommandError("hierarchy_comp_required")
        if bool(getattr(operator, "isObject", False)):
            return "object"
        if bool(getattr(operator, "isPanel", False)):
            return "panel"
        return "unsupported"

    def _hierarchy_identity_current(self, *operators):
        return all(self.operator_lookup(str(operator.path)) is operator for operator in operators)

    @classmethod
    def _hierarchy_connection_verified(cls, source, target, output_index, input_index):
        source_connector = source.outputCOMPConnectors[output_index]
        target_connector = target.inputCOMPConnectors[input_index]
        return (
            len(target_connector.connections) == 1
            and cls._connection_matches(target_connector.connections[0], source, output_index)
            and cls._hierarchy_edge_matches(source_connector, target, input_index)
        )

    @staticmethod
    def _hierarchy_edge_matches(source_connector, target, input_index):
        return any(
            str(connection.owner.path) == str(target.path)
            and int(connection.index) == input_index
            and bool(connection.isInput)
            for connection in source_connector.connections
        )

    def _connector_endpoints(self, payload):
        source = self.operator_lookup(payload["source_path"])
        target = self.operator_lookup(payload["target_path"])
        if source is None or target is None:
            raise AgentCommandError("operator_not_found")
        output_index = payload["output_index"]
        input_index = payload["input_index"]
        if output_index >= len(source.outputConnectors) or input_index >= len(
            target.inputConnectors
        ):
            raise AgentCommandError("connector_not_found")
        source_family = self._connector_family(source, source.outputConnectors[output_index])
        target_family = self._connector_family(target, target.inputConnectors[input_index])
        if source_family is None or source_family != target_family:
            raise AgentCommandError("operator_family_mismatch")
        return source, target, output_index, input_index

    @staticmethod
    def _connector_family(operator, connector):
        """Return the data family a regular connector carries.

        A COMP's regular connector carries the family of the In or Out Operator inside it
        (for example a Palette component's In TOP), not COMP.
        """
        family = str(operator.family)
        if family != "COMP":
            return family
        inner = getattr(connector, "inOP" if connector.isInput else "outOP", None)
        return None if inner is None else str(inner.family)

    @staticmethod
    def _connection_matches(connection, source, output_index):
        return (
            str(connection.owner.path) == str(source.path)
            and int(connection.index) == output_index
            and bool(connection.isOutput)
        )

    @staticmethod
    def _disconnect_connector(connector):
        try:
            connector.disconnect()
        except Exception:  # noqa: BLE001, S110 - rollback is best effort
            pass

    def _preflight_parameter(self, name, operator, payload, parameter):
        if name in {"parameters.get", "parameters.set"}:
            self._parameter_result(operator, payload["parameter"], parameter)
        if name == "parameters.set":
            self._require_parameter_writable(parameter)
            self._validate_parameter_write(parameter, payload)
            if payload["mode"] == "expression":
                try:
                    compile(payload["value"], "<parameter-expression>", "eval")
                except SyntaxError:
                    raise AgentCommandError("expression_invalid")
        if name == "parameters.pulse" and not getattr(parameter, "isPulse", False):
            raise AgentCommandError("parameter_not_pulseable")
        if name == "parameters.pulse":
            self._require_parameter_writable(parameter)

    @staticmethod
    def _require_parameter_writable(parameter):
        if getattr(parameter, "readOnly", False):
            raise AgentCommandError("parameter_read_only")
        if not bool(getattr(parameter, "enable", True)):
            raise AgentCommandError("parameter_disabled")
        if bool(getattr(parameter, "hidden", False)):
            raise AgentCommandError("parameter_obsolete")
        if hasattr(parameter, "page") and getattr(parameter, "page", None) is None:
            raise AgentCommandError("parameter_type_unsupported")

    def _validate_parameter_write(self, parameter, payload):
        kind = self._parameter_value_kind(parameter)
        mode = payload["mode"]
        if kind in {"pulse", "python", "sequence", "unknown"}:
            raise AgentCommandError("parameter_type_unsupported")
        if mode == "export" and kind not in {"boolean", "integer", "number"}:
            raise AgentCommandError("parameter_type_unsupported")
        value = payload.get("value")
        if mode == "bind":
            source = payload["source"]
            source_operator = self.operator_lookup(source["operator_path"])
            if source_operator is None or str(source_operator.path) != source["operator_path"]:
                raise AgentCommandError("parameter_source_not_found")
            self._parameter(source_operator, source["parameter"])
        if mode == "export":
            self._require_existing_export_source(parameter, payload["source"])
        if mode == "constant" and kind in {"operator", "multi_operator"}:
            self._parameter_constant_for_write(parameter, value)
        if mode != "constant":
            return
        expected = {
            "boolean": bool,
            "integer": int,
            "number": (int, float),
            "string": str,
            "menu": str,
        }.get(kind)
        if expected is not None and (
            not isinstance(value, expected) or kind == "integer" and type(value) is bool
        ):
            raise AgentCommandError("parameter_value_invalid")
        if kind == "menu" and value not in list(getattr(parameter, "menuNames", []) or []):
            raise AgentCommandError("parameter_value_invalid")

    def _set_parameter(self, payload):
        operator, parameter = self._parameter_for_payload(payload)
        operator_path = str(operator.path)
        self._preflight_parameter("parameters.set", operator, payload, parameter)
        before = self._parameter_snapshot(parameter)
        before_result = self._parameter_result(operator, payload["parameter"], parameter)
        try:
            if payload["mode"] == "expression":
                parameter.expr = payload["value"]
            elif payload["mode"] == "bind":
                source = payload["source"]
                source_operator = self.operator_lookup(source["operator_path"])
                if (
                    source_operator is None
                    or self._parameter(source_operator, source["parameter"]) is None
                ):
                    raise AgentCommandError("parameter_source_not_found")
                parameter.bindExpr = "op({!r}).par.{}".format(
                    source["operator_path"], source["parameter"]
                )
            elif payload["mode"] == "export":
                self._activate_parameter_export(parameter, payload["source"])
            else:
                parameter.val = self._parameter_constant_for_write(parameter, payload["value"])
        except AgentCommandError:
            raise
        except Exception as error:
            code = (
                "expression_invalid"
                if payload["mode"] == "expression"
                else "parameter_write_rejected"
            )
            self._rollback_parameter(
                operator_path, payload["parameter"], before, before_result, error
            )
            raise AgentCommandError(code) from error
        try:
            result = self._parameter_result(operator, payload["parameter"], parameter)
            expected = (
                self._canonical_parameter_source(payload.get("source"))
                if payload["mode"] in {"export", "bind"}
                else payload["value"]
            )
            actual = (
                result.get("source") if payload["mode"] in {"export", "bind"} else result["value"]
            )
            if result["mode"] != payload["mode"] or actual != expected:
                raise RuntimeError("parameter readback mismatch")
        except Exception as error:
            self._rollback_parameter(
                operator_path, payload["parameter"], before, before_result, error
            )
            raise AgentCommandError("parameter_write_rejected") from error
        return result

    @staticmethod
    def _canonical_parameter_source(source):
        if source is None:
            return None
        return {
            "kind": source["kind"],
            "operator_path": source["operator_path"],
            "channel": source.get("channel"),
            "parameter": source.get("parameter"),
        }

    def _parameter_constant_for_write(self, parameter, value):
        kind = self._parameter_value_kind(parameter)
        if kind not in {"operator", "multi_operator"}:
            return value
        paths = value if isinstance(value, list) else ([] if value is None else [value])
        if kind == "operator" and len(paths) > 1:
            raise AgentCommandError("parameter_value_invalid")
        operators = []
        for path in paths:
            target = self.operator_lookup(path)
            if target is None or str(target.path) != path:
                raise AgentCommandError("parameter_source_not_found")
            operators.append(target)
        if kind == "multi_operator":
            return operators
        return operators[0] if operators else None

    def _activate_parameter_export(self, parameter, source):
        self._require_existing_export_source(parameter, source)
        parameter.mode = getattr(getattr(builtins, "ParMode", None), "EXPORT", "export")

    def _require_existing_export_source(self, parameter, source):
        source_operator = self.operator_lookup(source["operator_path"])
        if source_operator is None or str(source_operator.path) != source["operator_path"]:
            raise AgentCommandError("parameter_source_not_found")
        try:
            channel = source_operator[source["channel"]]
        except Exception as error:
            raise AgentCommandError("parameter_source_not_found") from error
        if channel is None:
            raise AgentCommandError("parameter_source_not_found")
        current = getattr(parameter, "exportSource", None)
        current_owner = getattr(current, "owner", None)
        if (
            current is None
            or current_owner is None
            or str(current_owner.path) != source["operator_path"]
            or str(current.name) != source["channel"]
        ):
            raise AgentCommandError("parameter_export_source_unavailable")

    @classmethod
    def _parameter_snapshot(cls, parameter):
        return {
            "mode": cls._parameter_mode(parameter),
            "raw_mode": getattr(parameter, "mode", None),
            "val": getattr(parameter, "val", None),
            "expr": getattr(parameter, "expr", ""),
            "bind_expr": getattr(parameter, "bindExpr", ""),
        }

    def _rollback_parameter(self, operator_path, name, before, before_result, cause):
        try:
            operator = self.operator_lookup(operator_path)
            if operator is None or str(operator.path) != operator_path:
                raise AgentCommandError("parameter_not_found")
            parameter = self._parameter(operator, name)
            mode = before["mode"]
            if mode == "expression":
                parameter.expr = before["expr"]
            elif mode == "bind":
                parameter.bindExpr = before["bind_expr"]
            elif mode == "export":
                parameter.mode = before["raw_mode"]
            else:
                parameter.val = before["val"]
            restored = self._parameter_result(operator, name, parameter)
            if restored != before_result:
                raise RuntimeError("rollback readback mismatch")
        except AgentCommandError as error:
            if error.code == "parameter_not_found":
                raise AgentCommandError("parameter_outcome_unknown") from cause
            raise
        except Exception as error:
            raise AgentCommandError("parameter_rollback_failed") from error

    @staticmethod
    def _operator_result(operator):
        return {
            "path": str(operator.path),
            "name": str(operator.name),
            "op_type": str(operator.OPType),
            "family": str(operator.family),
        }

    @staticmethod
    def _parameter(operator, name):
        try:
            parameter = getattr(operator.par, name)
        except Exception:  # noqa: BLE001 - missing TD parameters raise tdAttributeError
            parameter = None
        if parameter is None:
            raise AgentCommandError("parameter_not_found")
        return parameter

    @classmethod
    def _parameter_result(cls, operator, name, parameter):
        mode = cls._parameter_mode(parameter)
        kind = cls._parameter_value_kind(parameter)
        source = cls._parameter_source(parameter, mode)
        if kind in {"python", "sequence", "unknown"}:
            value = None
        elif mode == "expression":
            value = parameter.expr
        elif kind in {"operator", "multi_operator"}:
            try:
                operators = list(parameter.evalOPs())
            except Exception as error:
                raise AgentCommandError("parameter_type_unsupported") from error
            paths = [str(item.path) for item in operators]
            if len(paths) > cls.MAX_MULTI_OP_PATHS:
                raise AgentCommandError("parameter_value_too_large")
            value = paths if kind == "multi_operator" else (paths[0] if paths else None)
        else:
            value = parameter.eval()
        if kind in {"python", "sequence", "unknown"} and value is None:
            value_type = kind
        elif kind == "operator" and (value is None or type(value) is str):
            value_type = "operator"
        elif kind == "multi_operator" and isinstance(value, list):
            value_type = "multi_operator"
        elif type(value) is bool:
            value_type = "boolean"
        elif type(value) is int:
            value_type = "integer"
        elif type(value) is float:
            value_type = "number"
        elif type(value) is str:
            value_type = "string"
        else:
            raise AgentCommandError("parameter_type_unsupported")
        return {
            "operator_path": str(operator.path),
            "parameter": name,
            "mode": mode,
            "value": value,
            "value_type": value_type,
            "source": source,
            "unsupported_reason": "opaque_or_structural"
            if kind in {"python", "sequence", "unknown"}
            else None,
        }

    @staticmethod
    def _parameter_source(parameter, mode):
        if mode == "export":
            source = getattr(parameter, "exportSource", None)
            owner = getattr(source, "owner", None)
            if source is None or owner is None:
                return None
            return {
                "kind": "export_channel",
                "operator_path": str(owner.path),
                "channel": str(source.name),
                "parameter": None,
            }
        if mode == "bind":
            master = getattr(parameter, "bindMaster", None)
            owner = getattr(master, "owner", None)
            if master is None or owner is None:
                return None
            return {
                "kind": "bind_parameter",
                "operator_path": str(owner.path),
                "channel": None,
                "parameter": str(master.name),
            }
        return None


class AgentExt:
    MAX_EXECUTION_RECORDS = 64
    MAX_OUTCOME_BYTES = 256 * 1024
    OUTCOME_CHUNK_BYTES = 24 * 1024
    MAX_TOTAL_OUTCOME_BYTES = 16 * 1024 * 1024
    MAX_ERROR_TEXT_BYTES = 16 * 1024
    # A Frame Batch stops between Commands after half a 60 fps frame (ADR 0005).
    FRAME_BATCH_BUDGET_SECONDS = 0.008
    # Room kept in an outcome for the envelope around a Frame Batch report.
    FRAME_BATCH_ENVELOPE_BYTES = 4 * 1024
    # python.execute: the file name its tracebacks show, and the JSON-escaped size each of
    # stdout, stderr, the returned value and the traceback is cut to, so that an outcome with all
    # four stays well inside MAX_OUTCOME_BYTES.
    PYTHON_FILENAME = "<td-cli>"
    PYTHON_TEXT_LIMIT = 32 * 1024

    CAPABILITIES = tuple(OperatorControl.HANDLERS) + (
        "batch.execute",
        "batch.execute:item_results",
        "plan.execute",
        "dat.text.get:offset",
        "parameters.list:options",
        "binary.export",
        "events.read",
        "project.metadata",
        "project.snapshot",
        "project.snapshot:options",
        "project.save",
        "python.execute",
        "ops.tox.import:root_child",
        "ops.tox.import:inventory_summary",
        "ops.destroy:inventory_summary",
        "ops.copy:inventory_summary",
        "ops.move:inventory_summary",
    )

    def __init__(self, owner_comp, operator_lookup=None, project_info=None, app_info=None):
        self.owner_comp = owner_comp
        self.operator_lookup = operator_lookup or (lambda path: op(path))
        self.project_info = project_info or getattr(builtins, "project", None)
        self.app_info = app_info or getattr(builtins, "app", None)
        if self.app_info is None or not hasattr(self.app_info, "build"):
            raise RuntimeError("TouchDesigner app build is required")
        manifest_dat = owner_comp.op("agent_manifest")
        catalog_dat = owner_comp.op("operator_catalog")
        if manifest_dat is None or catalog_dat is None:
            raise RuntimeError("Agent manifest and Operator catalog DATs are required")
        try:
            manifest = json.loads(manifest_dat.text)
            self.agent_version = str(manifest["agent_version"])
            self.protocol_versions = [int(version) for version in manifest["protocol_versions"]]
            self.read_only_commands = frozenset(
                str(name) for name in manifest["read_only_commands"]
            )
            self.frame_batch_commands = frozenset(
                str(name) for name in manifest["frame_batch_commands"]
            )
            operator_catalog = OperatorCatalog(json.loads(catalog_dat.text))
        except (KeyError, TypeError, ValueError) as error:
            raise RuntimeError("Operator catalog DAT is invalid") from error
        if operator_catalog.touchdesigner_build != str(self.app_info.build):
            raise RuntimeError("Operator catalog TouchDesigner build does not match runtime")
        self.operator_control = OperatorControl(
            self.operator_lookup,
            operator_catalog,
            protected_path=owner_comp.path,
            passive_lookup=getattr(_td_runtime, "passive", None),
        )
        runtime_session_id = builtins._td_cli_runtime_session_id
        state = getattr(builtins, "_td_cli_agent_state", None)
        if state is None or state["runtime_session_id"] != runtime_session_id:
            state = {
                "state_version": 2,
                "runtime_session_id": runtime_session_id,
                "instance_id": str(uuid.uuid4()),
                "execution_records": {},
                "outcome_bytes": 0,
                "events": [],
                "next_event_id": 1,
                "socket_generations": [],
                "current_socket_generation": None,
                "heartbeat_emissions": 0,
            }
            builtins._td_cli_agent_state = state
        elif state.get("state_version") != 2:
            state = {
                "state_version": 2,
                "runtime_session_id": runtime_session_id,
                "instance_id": state["instance_id"],
                "execution_records": {},
                "outcome_bytes": 0,
                "events": state.get("events", []),
                "next_event_id": state.get("next_event_id", 1),
                "socket_generations": [],
                "current_socket_generation": None,
                "heartbeat_emissions": 0,
            }
            builtins._td_cli_agent_state = state
        self.instance_id = state["instance_id"]
        self.execution_records = state["execution_records"]
        self.events = state.setdefault("events", [])
        state.setdefault("next_event_id", 1)
        state.setdefault("socket_generations", [])
        state.setdefault("current_socket_generation", None)
        state.setdefault("heartbeat_emissions", 0)
        self._state = state
        connection_state = owner_comp.fetch("_td_cli_connection_state", None, search=False)
        if (
            connection_state is None
            or connection_state["runtime_session_id"] != runtime_session_id
            or connection_state.get("owner_id") != owner_comp.id
        ):
            connection_state = {
                "runtime_session_id": runtime_session_id,
                "owner_id": owner_comp.id,
                "socket_generations": [],
                "current_socket_generation": None,
            }
            owner_comp.store("_td_cli_connection_state", connection_state)
        self._connection_state = connection_state
        self.connection_id = None
        self.draining = False
        self.last_heartbeat_at = 0.0
        self._heartbeat_generation = None
        self.runtime_active = False
        self.clock = time.perf_counter

    def onInitTD(self):
        if getattr(builtins, "_td_cli_building_artifact", False):
            return
        auth_table = self.owner_comp.op("auth_table")
        socket_dat = self.owner_comp.op("socketio1")
        if auth_table is None or socket_dat is None:
            raise RuntimeError("Agent runtime operators are required")
        self.runtime_active = False
        socket_dat.par.active = False
        auth_table.clear()
        self.runtime_active = True
        try:
            self.maintain_connection()
        except Exception:
            self.runtime_active = False
            raise
        self.owner_comp.op("heartbeat_execute").module.startScheduler()

    def set_connection_status(self, status):
        self.connection_status = status
        parameter = getattr(getattr(self.owner_comp, "par", None), "Connectionstate", None)
        if parameter is not None:
            parameter.val = status

    def maintain_connection(self):
        if not self.runtime_active or self.connection_id or self.draining:
            return
        socket_dat = self.owner_comp.op("socketio1")
        if socket_dat.par.active:
            return  # SocketIO DAT owns network reconnect; do not reset it on each tick.
        auth_table = self.owner_comp.op("auth_table")
        try:
            self.refresh_auth(auth_table)
        except FileNotFoundError:
            self.set_connection_status("waiting_for_daemon")
            return
        except Exception:
            auth_table.clear()
            self.set_connection_status("auth_error")
            raise
        self.set_connection_status("connecting")
        socket_dat.par.active = True
        socket_dat.par.reset.pulse()

    def onDestroyTD(self):
        self.runtime_active = False
        self._connection_state["current_socket_generation"] = None
        self.connection_id = None
        self.stop_heartbeat()
        socket_dat = self.owner_comp.op("socketio1")
        if socket_dat is not None:
            socket_dat.par.active = False
        auth_table = self.owner_comp.op("auth_table")
        if auth_table is not None:
            auth_table.clear()

    def registration_payload(self):
        return {
            "instance_id": self.instance_id,
            "agent_version": self.agent_version,
            "td_build": str(self.app_info.build),
            "protocol_versions": self.protocol_versions,
            "capabilities": list(self.CAPABILITIES),
            "status": "draining" if self.draining else "online",
            "project": self.project_identity(),
        }

    def heartbeat_payload(self):
        return {
            "instance_id": self.instance_id,
            "connection_id": self.connection_id,
            "status": "draining" if self.draining else "online",
        }

    def heartbeat_report(self):
        """The periodic heartbeat, which also follows a save-as or a newly opened project."""
        return {**self.heartbeat_payload(), "project": self.project_identity()}

    def project_identity(self):
        if self.project_info is None:
            return None
        try:
            return {"name": str(self.project_info.name), "folder": str(self.project_info.folder)}
        except Exception:  # noqa: BLE001 - identity is advisory; never block a heartbeat
            return None

    def rebind_connection(self, connection_id):
        self.connection_id = connection_id
        self.set_connection_status("online")
        for record in self.execution_records.values():
            record["connection_id"] = connection_id
            if record["phase"] == "outcome":
                record["outcome"]["connection_id"] = connection_id

    def begin_socket_generation(self):
        generation = str(uuid.uuid4())
        self._connection_state["socket_generations"].append(generation)
        self._connection_state["current_socket_generation"] = generation
        return generation

    def end_socket_generation(self):
        generations = self._connection_state["socket_generations"]
        if not generations:
            return False
        generation = generations.pop(0)
        if generation != self._connection_state["current_socket_generation"]:
            return False
        self._connection_state["current_socket_generation"] = None
        self.connection_id = None
        self.stop_heartbeat()
        return True

    def start_heartbeat(self):
        self._heartbeat_generation = str(uuid.uuid4())
        return self._heartbeat_generation

    def stop_heartbeat(self):
        self._heartbeat_generation = None

    def heartbeat_active(self, generation):
        return generation == self._heartbeat_generation

    def mark_heartbeat(self):
        self.last_heartbeat_at = time.monotonic()
        self._state["heartbeat_emissions"] += 1

    def dispatch(self, request):
        """Record a dispatched Request so the same callback can execute it (Protocol v4).

        Returns ``("execute", envelope)`` for a new record, ``("request_outcome", outcome)``
        to replay a retained outcome, ``("request_rejected", payload)`` before any execution,
        or ``(None, None)`` for a repeated delivery of a Request already being executed.
        """
        request_id = str(request.get("request_id", ""))
        envelope = self._request_envelope(request_id)
        execution_id = str(request.get("execution_id") or "")
        if (
            request.get("instance_id") != self.instance_id
            or request.get("connection_id") != self.connection_id
            or not execution_id
        ):
            return "request_rejected", {**envelope, "code": "request_identity_invalid"}
        command = request.get("command")
        canonical = json.dumps(command, separators=(",", ":"), sort_keys=True)
        existing = self.execution_records.get(request_id)
        if existing is not None:
            if (
                existing["canonical_command"] != canonical
                or existing["instance_id"] != self.instance_id
                or existing["connection_id"] != self.connection_id
                or existing["execution_id"] != execution_id
            ):
                return "request_rejected", {**envelope, "code": "request_id_conflict"}
            if existing["phase"] == "outcome":
                return "request_outcome", dict(existing["outcome"])
            return None, None
        if self.draining:
            return "request_rejected", {**envelope, "code": "instance_draining"}
        if len(self.execution_records) >= self.MAX_EXECUTION_RECORDS:
            return "request_rejected", {**envelope, "code": "execution_capacity_full"}
        if any(other["execution_id"] == execution_id for other in self.execution_records.values()):
            return "request_rejected", {**envelope, "code": "request_identity_invalid"}
        self.execution_records[request_id] = {
            "request_id": request_id,
            "instance_id": self.instance_id,
            "connection_id": self.connection_id,
            "canonical_command": canonical,
            "command": command,
            "phase": "authorized",
            "execution_id": execution_id,
            "outcome": None,
            "outcome_bytes": 0,
        }
        return "execute", envelope

    def execute_authorized(self, request_id, execution_id):
        record = self.execution_records.get(request_id)
        if (
            record is None
            or record["phase"] != "authorized"
            or record["execution_id"] != execution_id
        ):
            return None
        record["phase"] = "executing"
        command = record["command"]
        status = "succeeded"
        result = None
        error_payload = None
        try:
            result = self._wire_value(self.execute_command(command))
        except AgentCommandError as error:
            status = "unknown" if error.code.endswith("_outcome_unknown") else "failed"
            error_payload = self._outcome_error(error.code, error.details)
        except Exception:  # noqa: BLE001 - generic TD exceptions require effect classification
            if command["name"] in self.read_only_commands:
                status = "failed"
                error_payload = self._outcome_error("internal_error")
            else:
                status = "unknown"
                error_payload = self._outcome_error("request_outcome_unknown")
        outcome = {
            **self._request_envelope(request_id),
            "execution_id": execution_id,
            "status": status,
            "result": result,
            "error": error_payload,
        }
        size = self._outcome_size(outcome)
        if size > self.MAX_OUTCOME_BYTES:
            status = "failed" if command["name"] in self.read_only_commands else "unknown"
            code = "result_too_large" if status == "failed" else "request_outcome_unknown"
            outcome.update(status=status, result=None, error=self._outcome_error(code))
            size = self._outcome_size(outcome)
        if self._state["outcome_bytes"] + size > self.MAX_TOTAL_OUTCOME_BYTES:
            outcome.update(
                status="unknown",
                result=None,
                error=self._outcome_error("outcome_capacity_exceeded"),
            )
            size = self._outcome_size(outcome)
        record.update(phase="outcome", outcome=outcome, outcome_bytes=size)
        self._state["outcome_bytes"] += size
        self._record_event(
            "command.succeeded" if outcome["status"] == "succeeded" else "command.failed",
            request_id,
            None if outcome["status"] == "succeeded" else outcome["error"]["code"],
        )
        return dict(outcome)

    def replay_records(self):
        return [
            dict(record["outcome"])
            for _, record in sorted(self.execution_records.items())
            if record["phase"] == "outcome"
        ]

    def synchronization_records(self):
        records = []
        for request_id, record in sorted(self.execution_records.items()):
            if record["phase"] == "outcome":
                records.append({"phase": "outcome", **record["outcome"]})
            else:
                records.append(
                    {
                        "phase": record["phase"],
                        "request_id": request_id,
                        "execution_id": record["execution_id"],
                    }
                )
        return records

    def outcome_chunks(self, outcome):
        """Encode one retained outcome into bounded, ordered SocketIO events."""
        payload = json.dumps(outcome, separators=(",", ":"), sort_keys=True)
        return [
            {
                **self._request_envelope(outcome["request_id"]),
                "execution_id": outcome["execution_id"],
                "chunk_index": index,
                "chunk_count": (len(payload) + self.OUTCOME_CHUNK_BYTES - 1)
                // self.OUTCOME_CHUNK_BYTES,
                "payload": payload[offset : offset + self.OUTCOME_CHUNK_BYTES],
            }
            for index, offset in enumerate(range(0, len(payload), self.OUTCOME_CHUNK_BYTES))
        ]

    def authorized_records(self):
        return [
            (request_id, record["execution_id"])
            for request_id, record in sorted(self.execution_records.items())
            if record["phase"] == "authorized"
        ]

    def retention_snapshot(self):
        return {
            "record_count": len(self.execution_records),
            "outcome_bytes": self._state["outcome_bytes"],
        }

    def acknowledge_outcome(self, request_id, execution_id=None):
        record = self.execution_records.get(request_id)
        if record is None or record["phase"] != "outcome":
            return False
        if execution_id is not None and record["execution_id"] != execution_id:
            return False
        self._state["outcome_bytes"] -= record["outcome_bytes"]
        del self.execution_records[request_id]
        return True

    def release_record(self, request_id):
        record = self.execution_records.get(request_id)
        if record is None:
            return False
        self._state["outcome_bytes"] -= record["outcome_bytes"]
        del self.execution_records[request_id]
        return True

    def _request_envelope(self, request_id):
        return {
            "request_id": request_id,
            "instance_id": self.instance_id,
            "connection_id": self.connection_id,
        }

    @staticmethod
    def _outcome_error(code, details=None):
        return {"code": code, "message": code, "details": dict(details or {}), "retryable": False}

    @classmethod
    def _wire_value(cls, value):
        """Remove optional nulls that locked SocketIO DAT cannot serialize."""
        if isinstance(value, dict):
            return {key: cls._wire_value(item) for key, item in value.items() if item is not None}
        if isinstance(value, list):
            return [
                {"__td_cli_null__": True} if item is None else cls._wire_value(item)
                for item in value
            ]
        return value

    def execute_command(self, command):
        self.operator_control.protected_path = str(self.owner_comp.path)
        name = command["name"]
        payload = command["input"]
        if name == "project.metadata":
            return self._project_metadata()
        if name == "project.save":
            return self._save_project(payload)
        if name == "python.execute":
            return self._execute_python(payload["source"])
        if name == "events.read":
            return self._events(payload)
        if name == "batch.execute":
            commands = payload["commands"]
            if any(
                item["name"] not in self.read_only_commands or item["name"] == "batch.execute"
                for item in commands
            ):
                raise AgentCommandError("command_unsupported")
            results = [self._batch_item(item) for item in commands]
            return {
                "results": results,
                "failed_count": sum(not item["ok"] for item in results),
            }
        if name == "plan.execute":
            return self._frame_batch(payload["commands"])
        if name in OperatorControl.HANDLERS:
            return self.operator_control.execute(command)
        operator = self.operator_lookup(payload["operator_path"])
        if operator is None:
            raise AgentCommandError("operator_not_found")
        if name == "project.snapshot":
            return self._snapshot(operator, payload)
        if name == "binary.export":
            return self._binary_export(operator, payload)
        raise AgentCommandError("command_unsupported")

    def _batch_item(self, command):
        """Run one Command of a batch; its failure is reported in place, not raised."""
        try:
            return {"ok": True, "result": self.execute_command(command)}
        except AgentCommandError as error:
            return {"ok": False, "error": self._outcome_error(error.code, error.details)}
        except Exception:  # noqa: BLE001 - a failed mutation may have changed the project
            code = (
                "internal_error"
                if command["name"] in self.read_only_commands
                else "request_outcome_unknown"
            )
            return {"ok": False, "error": self._outcome_error(code)}

    def _frame_batch(self, commands):
        """Run Commands in order until one fails or the frame budget is spent; never roll back."""
        if any(item["name"] not in self.frame_batch_commands for item in commands):
            raise AgentCommandError("command_unsupported")
        started = self.clock()
        results = []
        stopped_reason = "completed"
        for command in commands:
            if results and self.clock() - started > self.FRAME_BATCH_BUDGET_SECONDS:
                stopped_reason = "frame_budget"
                break
            results.append(self._batch_item(command))
            if not results[-1]["ok"]:
                stopped_reason = "failed"
                break
        report = {
            "results": results,
            "executed_count": len(results),
            "stopped_reason": stopped_reason,
        }
        if self._outcome_size(report) > self.MAX_OUTCOME_BYTES - self.FRAME_BATCH_ENVELOPE_BYTES:
            # The Commands already ran, so only their results are dropped, never their status.
            report["results"] = [
                {key: value for key, value in item.items() if key != "result"} for item in results
            ]
            report["results_omitted"] = True
        return report

    @staticmethod
    def _outcome_size(value):
        return len(json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8"))

    def _snapshot(self, root, payload):
        maximum = payload["max_operators"]
        root_path = str(root.path)
        cursor = payload.get("cursor")
        paginate = cursor is not None or payload.get("paginate", False)
        offset, expected_path = 0, None
        if cursor is not None:
            offset, expected_path = self._decode_snapshot_cursor(
                cursor, root_path, payload["max_depth"]
            )
        rows = []
        queue = collections.deque([(root, 0)])
        index = 0
        while queue:
            operator, depth = queue.popleft()
            if depth < payload["max_depth"]:
                queue.extend(
                    (child, depth + 1)
                    for child in sorted(operator.children, key=lambda child: str(child.path))
                )
            if index < offset:
                index += 1
                continue
            if index == offset and expected_path not in (None, str(operator.path)):
                raise AgentCommandError("snapshot_cursor_stale")
            if len(rows) >= maximum:
                if not paginate:
                    raise AgentCommandError("result_too_large")
                next_cursor = self._encode_snapshot_cursor(
                    root_path, payload["max_depth"], index, str(operator.path)
                )
                return {"root_path": root_path, "operators": rows, "next_cursor": next_cursor}
            row = {**self._operator_result(operator), "depth": depth}
            if payload.get("include_connections", False):
                row["connections"] = [
                    {
                        "target_path": str(connection.owner.path),
                        "output_index": int(connector.index),
                        "input_index": int(connection.index),
                    }
                    for connector in getattr(operator, "outputConnectors", [])
                    for connection in connector.connections
                ]
            rows.append(row)
            index += 1
        if offset and index <= offset:
            # The operator the cursor pointed at is gone: the network shrank between pages.
            raise AgentCommandError("snapshot_cursor_stale")
        return {"root_path": root_path, "operators": rows, "next_cursor": None}

    @staticmethod
    def _encode_snapshot_cursor(root_path, max_depth, offset, next_path):
        state = {"root": root_path, "max_depth": max_depth, "offset": offset, "next": next_path}
        raw = json.dumps(state, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @staticmethod
    def _decode_snapshot_cursor(cursor, root_path, max_depth):
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            state = json.loads(raw.decode("utf-8"))
            offset, next_path = state["offset"], state["next"]
            valid = (
                state["root"] == root_path
                and state["max_depth"] == max_depth
                and type(offset) is int
                and offset > 0
                and isinstance(next_path, str)
            )
        except (ValueError, TypeError, KeyError, UnicodeDecodeError):
            valid = False
        if not valid:
            raise AgentCommandError("invalid_arguments")
        return offset, next_path

    @staticmethod
    def _binary_export(operator, payload):
        format_name = payload["format"]
        family = str(operator.family)
        if format_name == "tox" and family != "COMP":
            raise AgentCommandError("command_unsupported")
        if format_name == "png" and family != "TOP":
            raise AgentCommandError("command_unsupported")
        try:
            raw = bytes(
                operator.saveByteArray() if format_name == "tox" else operator.saveByteArray(".png")
            )
        except Exception:  # noqa: BLE001 - TouchDesigner raises tdError subclasses
            raise AgentCommandError("internal_error")
        if len(raw) > payload["max_bytes"]:
            raise AgentCommandError("result_too_large")
        return {
            "operator_path": str(operator.path),
            "format": format_name,
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "data_base64": base64.b64encode(raw).decode("ascii"),
        }

    @staticmethod
    def _project_file_digest(path):
        maximum = 64 * 1024 * 1024
        before = path.stat()
        if not 0 < before.st_size <= maximum:
            raise ValueError("project size outside limit")
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            while size <= maximum:
                chunk = stream.read(min(1024 * 1024, maximum + 1 - size))
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
        after = path.stat()
        identity = ("st_dev", "st_ino", "st_size", "st_mtime_ns")
        if (
            size > maximum
            or size != after.st_size
            or any(getattr(before, field) != getattr(after, field) for field in identity)
        ):
            raise ValueError("project changed during read")
        return size, digest.hexdigest()

    def _save_project(self, payload):
        try:
            path = Path(payload["expected_path"])
            current = Path(self.project_info.folder) / self.project_info.name
            if (
                not path.is_absolute()
                or str(path).startswith("\\\\")
                or ":" in str(path)[2:]
                or path.suffix.lower() != ".toe"
                or path != current
            ):
                raise AgentCommandError("project_path_mismatch")
            flag = getattr(__import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            for item in (path, *path.parents):
                if getattr(item.lstat(), "st_file_attributes", 0) & flag:
                    raise ValueError("reparse path")
            if not path.is_file():
                raise ValueError("not a regular file")
            _, digest = self._project_file_digest(path)
            if digest != payload["expected_sha256"]:
                raise AgentCommandError("project_file_changed")
        except AgentCommandError:
            raise
        except Exception as error:
            raise AgentCommandError("project_file_unavailable") from error
        try:
            if self.project_info.save(str(path), saveExternalToxs=False) is not True:
                raise ValueError("save not confirmed")
            if Path(self.project_info.folder) / self.project_info.name != path:
                raise ValueError("current project changed")
            size, digest = self._project_file_digest(path)
            return {"path": str(path), "size_bytes": size, "sha256": digest}
        except Exception as error:
            raise AgentCommandError("project_save_outcome_unknown") from error

    def _execute_python(self, source):
        """Run Python as the Textport would, on the main thread inside the dispatch callback.

        A final expression statement is evaluated and returned: as JSON text when it serializes,
        otherwise as its repr. Nothing is rolled back when the code raises.
        """
        filename = self.PYTHON_FILENAME
        try:
            tree = ast.parse(source, filename, "exec")
            final = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
            body = compile(tree, filename, "exec")
            expression = (
                compile(ast.Expression(final.value), filename, "eval")
                if final is not None
                else None
            )
        except (SyntaxError, ValueError) as error:
            # Nothing ran: the source did not compile.
            raise AgentCommandError(
                "python_syntax_error", self._python_error(error, None, "", "")
            ) from None
        namespace = self._python_namespace()
        stdout, stderr = io.StringIO(), io.StringIO()
        # Registered so that tracebacks quote the failing source lines.
        linecache.cache[filename] = (len(source), None, source.splitlines(True), filename)
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exec(body, namespace)  # noqa: S102 - running the submitted code is the Command
                value = eval(expression, namespace) if expression is not None else None
        except BaseException as error:  # noqa: BLE001 - user code may raise SystemExit too
            raise AgentCommandError(
                "python_exception",
                self._python_error(
                    error, error.__traceback__, stdout.getvalue(), stderr.getvalue()
                ),
            ) from None
        finally:
            linecache.cache.pop(filename, None)
        result = {"value_type": "none"}
        if value is not None:
            result.update(self._python_value(value))
        for stream, text in (("stdout", stdout.getvalue()), ("stderr", stderr.getvalue())):
            result[stream], result[f"{stream}_truncated"] = self._bounded_text(text)
        return result

    def _python_namespace(self):
        """Fresh Textport-like globals for one run: the td module's names, td itself, and
        ``me`` as the root COMP."""
        namespace = {}
        if _td_runtime is not None:
            namespace.update(
                (name, getattr(_td_runtime, name))
                for name in dir(_td_runtime)
                if not name.startswith("_")
            )
            namespace["td"] = _td_runtime
        lookup = namespace.get("op") or self.operator_lookup
        namespace.update(
            __name__="__td_cli__",
            __builtins__=builtins,
            op=lookup,
            me=lookup("/"),
            project=self.project_info,
            app=self.app_info,
        )
        return namespace

    def _python_value(self, value):
        try:
            encoded = json.dumps(value, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError):
            encoded = None
        if encoded is not None:
            bounded, truncated = self._bounded_text(encoded)
            if not truncated:
                return {"value_type": "json", "value_json": bounded}
        try:
            text = repr(value)
        except Exception as error:  # noqa: BLE001 - a broken __repr__ must not lose the outcome
            text = f"<{type(value).__name__} object; repr raised {type(error).__name__}>"
        bounded, truncated = self._bounded_text(text)
        return {"value_type": "repr", "value_repr": bounded, "value_truncated": truncated}

    def _python_error(self, error, trace, stdout, stderr):
        # Start the traceback at the submitted code, not at this Agent's own frames.
        while trace is not None and trace.tb_frame.f_code.co_filename != self.PYTHON_FILENAME:
            trace = trace.tb_next
        text = "".join(traceback.format_exception(type(error), error, trace))
        details = {"exception_type": type(error).__name__}
        details["traceback"], details["traceback_truncated"] = self._bounded_text(text)
        if isinstance(error, SyntaxError):
            details.update(
                (field, value)
                for field, value in (("line", error.lineno), ("offset", error.offset))
                if isinstance(value, int)
            )
        for stream, captured in (("stdout", stdout), ("stderr", stderr)):
            details[stream], details[f"{stream}_truncated"] = self._bounded_text(captured)
        return details

    @classmethod
    def _bounded_text(cls, text):
        """Cut text so that its JSON-escaped form stays within PYTHON_TEXT_LIMIT."""
        limit = cls.PYTHON_TEXT_LIMIT
        if len(json.dumps(text)) - 2 <= limit:
            return text, False
        size = 0
        for index, character in enumerate(text[:limit]):
            size += len(json.dumps(character)) - 2
            if size > limit:
                return text[:index], True
        return text[:limit], True

    def _project_metadata(self):
        if self.project_info is None:
            raise AgentCommandError("internal_error")
        return {
            "name": str(self.project_info.name),
            "folder": str(self.project_info.folder),
            "saved_with": {
                "version": str(self.project_info.saveVersion),
                "build": str(self.project_info.saveBuild),
                "time": str(self.project_info.saveTime),
                "os_name": str(self.project_info.saveOSName),
                "os_version": str(self.project_info.saveOSVersion),
            },
        }

    def _events(self, payload):
        after = payload["after"]
        events = [item for item in self.events if item["id"] > after][: payload["limit"]]
        root = self.operator_lookup("/") if payload["include_errors"] else None
        # OP.errors() returns one str in which a single error may span several lines, so the
        # text is kept verbatim and only bounded, never split into guessed messages.
        encoded = str(root.errors(recurse=True) if root else "").encode("utf-8")
        truncated = len(encoded) > self.MAX_ERROR_TEXT_BYTES
        errors = encoded[: self.MAX_ERROR_TEXT_BYTES].decode("utf-8", errors="ignore")
        return {
            "events": events,
            "errors": errors,
            "errors_truncated": truncated,
            "next_after": events[-1]["id"] if events else after,
        }

    def _record_event(self, kind, request_id, code=None):
        event = {"id": self._state["next_event_id"], "kind": kind, "request_id": request_id}
        if code is not None:
            event["code"] = code
        self._state["next_event_id"] += 1
        self.events.append(event)
        del self.events[:-1000]

    @staticmethod
    def _operator_result(operator):
        return {
            "path": str(operator.path),
            "name": str(operator.name),
            "op_type": str(operator.OPType),
            "family": str(operator.family),
        }

    def begin_draining(self):
        self.draining = True

    def end_draining(self):
        self.draining = False

    def refresh_auth(self, table):
        token_path = Path(os.environ["LOCALAPPDATA"]) / "touchdesigner-cli" / "state" / "auth.token"
        token = token_path.read_text(encoding="ascii").strip()
        if len(token) != 64:
            raise RuntimeError("auth.token is malformed")
        table.clear()
        table.appendRow(["token", token])

    @staticmethod
    def clear_auth(table):
        table.clear()
