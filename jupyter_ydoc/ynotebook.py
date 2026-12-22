# Copyright (c) Jupyter Development Team.
# Distributed under the terms of the Modified BSD License.

import asyncio
import copy
import json
import warnings
from collections.abc import Callable, Iterator, Set
from functools import partial
from typing import Any
from uuid import uuid4

import anyio
from pycrdt import Array, Awareness, Doc, Map, Text

from .utils import cast_all
from .ybasedoc import YBaseDoc
from .yunicode import _set_text

# The default major version of the notebook format.
NBFORMAT_MAJOR_VERSION = 4
# The default minor version of the notebook format.
NBFORMAT_MINOR_VERSION = 5

_CELL_KEY_TYPE_MAP = {"metadata": Map, "source": Text, "outputs": Array}

# What JupyterLab shows in place of a password reply.
_PASSWORD_MASK = "········"


def _is_stdin_output(output: Any, msg_id: str | None = None) -> bool:
    return (
        isinstance(output, Map)
        and output.get("output_type") == "stdin"
        and (msg_id is None or output.get("msg_id") == msg_id)
    )


def _find_stdin_output(cells: Array, msg_id: str) -> tuple[Array, int, Map] | None:
    with cells.doc.transaction():
        for ycell in cells:
            outputs = ycell.get("outputs")
            if outputs is None:
                continue
            for index, output in enumerate(outputs):
                if _is_stdin_output(output, msg_id):
                    return outputs, index, output
    return None


def add_stdin_output(outputs: Array, msg_id: str, prompt: str = "", password: bool = False) -> Map:
    """
    Appends a pending input request of the kernel to the outputs of a code cell.

    A server calls it when the kernel sends an ``input_request``. The entry does not hold
    the reply: clients send the reply to the server, and the server then calls
    :func:`replace_stdin_output`. :meth:`YNotebook.get` leaves pending entries out.

    .. code-block:: json

        {
            "output_type": "stdin",
            "msg_id": "<msg_id of the input_request>",
            "prompt": "Who are you?",
            "password": false
        }

    :param outputs: The outputs of the code cell.
    :type outputs: :class:`pycrdt.Array`
    :param msg_id: The ``msg_id`` of the kernel's ``input_request``.
    :type msg_id: str
    :param prompt: The prompt of the ``input_request``.
    :type prompt: str
    :param password: Whether the kernel asks for a password.
    :type password: bool
    :return: The appended entry.
    :rtype: :class:`pycrdt.Map`
    """
    stdin_output = Map(
        {
            "output_type": "stdin",
            "msg_id": msg_id,
            "prompt": prompt,
            "password": password,
        }
    )
    outputs.append(stdin_output)
    return stdin_output


def replace_stdin_output(cells: Array, msg_id: str, value: str) -> bool:
    """
    Replaces a pending input request with a ``stdin`` stream output that shows the reply.

    A server calls it after it sends the ``input_reply`` to the kernel. It looks for the
    request in every cell, because moving a cell or undoing its deletion replaces the cell
    and its outputs. The stream has the text that JupyterLab writes for a reply: the prompt,
    a space and the reply, or eight dots in place of a password.

    :param cells: The cells of the notebook, :attr:`YNotebook.ycells`.
    :type cells: :class:`pycrdt.Array`
    :param msg_id: The ``msg_id`` of the kernel's ``input_request``.
    :type msg_id: str
    :param value: The reply.
    :type value: str
    :return: Whether a pending entry with this ``msg_id`` was replaced. It is ``False``
        when an earlier reply already replaced it, or when the entry was removed.
    :rtype: bool
    """
    found = _find_stdin_output(cells, msg_id)
    if found is None:
        return False
    outputs, index, output = found
    shown = _PASSWORD_MASK if output.get("password") else value
    stream = Map(
        {
            "output_type": "stream",
            "name": "stdin",
            "text": Text(f"{output.get('prompt', '')} {shown}\n"),
        }
    )
    with outputs.doc.transaction():
        del outputs[index]
        outputs.insert(index, stream)
    return True


def remove_stdin_outputs(cells: Array, keep: Set[str] = frozenset()) -> int:
    """
    Removes the pending input requests whose ``msg_id`` is not in ``keep``.

    A server calls it when a kernel stops waiting for input (restart, interrupt or
    shutdown), and after the server loads a document.

    :param cells: The cells of the notebook, :attr:`YNotebook.ycells`.
    :type cells: :class:`pycrdt.Array`
    :param keep: The ``msg_id`` of each request that a kernel still waits for.
    :type keep: Set[str]
    :return: The number of removed entries.
    :rtype: int
    """
    removed = 0
    with cells.doc.transaction():
        for ycell in cells:
            outputs = ycell.get("outputs")
            if outputs is None:
                continue
            for index in reversed(range(len(outputs))):
                output = outputs[index]
                if _is_stdin_output(output) and output.get("msg_id") not in keep:
                    del outputs[index]
                    removed += 1
    return removed


class YNotebook(YBaseDoc):
    """
    Extends :class:`YBaseDoc`, and represents a Notebook document.

    Schema:

    .. code-block:: json

        {
            "state": YMap,
            "meta": YMap[
                "nbformat": Int,
                "nbformat_minor": Int,
                "metadata": YMap
            ],
            "cells": YArray[
                YMap[
                    "id": str,
                    "cell_type": str,
                    "source": YText,
                    "metadata": YMap,
                    "execution_state": str,
                    "execution_count": Int | None,
                    "outputs": [] | None,
                    "attachments": {} | None
                ]
            ]
        }
    """

    def __init__(self, ydoc: Doc | None = None, awareness: Awareness | None = None):
        """
        Constructs a YNotebook.

        :param ydoc: The :class:`pycrdt.Doc` that will hold the data of the document, if provided.
        :type ydoc: :class:`pycrdt.Doc`, optional.
        :param awareness: The :class:`pycrdt.Awareness` that shares non persistent data
                          between clients.
        :type awareness: :class:`pycrdt.Awareness`, optional.
        """
        super().__init__(ydoc, awareness)
        self._ymeta = self._ydoc.get("meta", type=Map)
        self._ycells = self._ydoc.get("cells", type=Array)
        self.undo_manager.expand_scope(self._ycells)

    @property
    def version(self) -> str:
        """
        Returns the version of the document.

        :return: Document's version.
        :rtype: str
        """
        return "2.0.0"

    @property
    def ycells(self):
        """
        Returns the Y-cells.

        :return: The Y-cells.
        :rtype: :class:`pycrdt.Array`
        """
        return self._ycells

    @property
    def cell_number(self) -> int:
        """
        Returns the number of cells in the notebook.

        :return: The cell number.
        :rtype: int
        """
        return len(self._ycells)

    def get_cell(self, index: int) -> dict[str, Any]:
        """
        Returns a cell.

        :param index: The index of the cell.
        :type index: int

        :return: A cell.
        :rtype: Dict[str, Any]
        """
        return self._cell_to_py(self._ycells[index])

    def _cell_to_py(self, ycell: Map, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        if meta is None:
            meta = self._ymeta.to_py()
        cell = ycell.to_py()
        assert cell is not None
        cell.pop("execution_state", None)
        cast_all(cell, float, int)  # cells coming from Yjs have e.g. execution_count as float
        if (
            "id" in cell
            and int(meta.get("nbformat", 0)) == 4
            and int(meta.get("nbformat_minor", 0)) <= 4
        ):
            # strip cell IDs if we have notebook format 4.0-4.4
            del cell["id"]
        if (
            "attachments" in cell
            and cell["cell_type"] in ("raw", "markdown")
            and not cell["attachments"]
        ):
            del cell["attachments"]
        if "outputs" in cell:
            # pending input requests are not nbformat outputs
            cell["outputs"] = [
                output for output in cell["outputs"] if output.get("output_type") != "stdin"
            ]
        return cell

    def append_cell(self, value: dict[str, Any]) -> None:
        """
        Appends a cell.

        :param value: A cell.
        :type value: Dict[str, Any]
        """
        ycell = self.create_ycell(value)
        self._ycells.append(ycell)

    def set_cell(
        self, index: int, value: dict[str, Any] | None = None, *, source: str | None = None
    ) -> None:
        """
        Replaces a cell or updates its source in place.

        Provide exactly one of ``value`` or ``source``. Updating the source
        preserves the existing cell and shared text, using granular text changes
        where practical.

        :param index: The index of the cell.
        :type index: int

        :param value: A replacement cell.
        :type value: Dict[str, Any], optional
        :param source: The new source of the cell.
        :type source: str, optional
        :raises ValueError: If neither or both of ``value`` and ``source`` are provided.
        """
        if (value is None) == (source is None):
            raise ValueError("Provide exactly one of value or source")
        if source is not None:
            _set_text(self._ydoc, self._ycells[index]["source"], source)
        else:
            assert value is not None
            ycell = self.create_ycell(value)
            self.set_ycell(index, ycell)

    def create_ycell(self, value: dict[str, Any]) -> Map:
        """
        Creates YMap with the content of the cell.

        :param value: A cell.
        :type value: Dict[str, Any]

        :return: A new cell.
        :rtype: :class:`pycrdt.Map`
        """
        cell = copy.deepcopy(value)
        if "id" not in cell:
            cell["id"] = str(uuid4())
        cell_type = cell["cell_type"]
        cell_source = cell["source"]
        cell_source = "".join(cell_source) if isinstance(cell_source, list) else cell_source
        cell["source"] = Text(cell_source)
        cell["metadata"] = Map(cell.get("metadata", {}))

        if cell_type in ("raw", "markdown"):
            if "attachments" in cell and not cell["attachments"]:
                del cell["attachments"]
        elif cell_type == "code":
            outputs = cell.get("outputs", [])
            cell["outputs"] = Array(self._create_youtputs(outputs, copy_outputs=False))
            cell["execution_state"] = "idle"

        return Map(cell)

    def _create_youtputs(
        self, outputs: list[dict[str, Any]], copy_outputs: bool = True
    ) -> list[Map]:
        if copy_outputs:
            outputs = copy.deepcopy(outputs)
        youtputs = []
        for output in outputs:
            if output.get("output_type") == "stream":
                text = output.get("text", "")
                if isinstance(text, str):
                    ytext = Text(text)
                else:
                    ytext = Text("".join(text))
                output["text"] = ytext
            youtputs.append(Map(output))
        return youtputs

    def _set_ycell_outputs(self, ycell: Map, outputs: list[dict[str, Any]]) -> None:
        if not isinstance(ycell.get("outputs"), Array):
            ycell["outputs"] = Array()
        youtputs: Array = ycell["outputs"]
        youtputs.clear()
        youtputs.extend(self._create_youtputs(outputs))

    def _outputs_should_be_delayed(
        self, outputs: list[dict[str, Any]], delay_outputs_above_mb: float | None
    ) -> bool:
        if delay_outputs_above_mb is None or not outputs:
            return False

        max_size = delay_outputs_above_mb * 1024 * 1024
        output_size = 0
        for chunk in json.JSONEncoder(
            ensure_ascii=False,
            separators=(",", ":"),
        ).iterencode(outputs):
            output_size += len(chunk.encode("utf-8"))
            if output_size > max_size:
                return True
        return False

    def set_ycell(self, index: int, ycell: Map) -> None:
        """
        Sets a Y cell into the indicated position.

        :param index: The index of the cell.
        :type index: int

        :param ycell: A YMap with the content of a cell.
        :type ycell: :class:`pycrdt.Map`
        """
        self._ycells[index] = ycell

    def get(self, deduplicate: bool = True) -> dict:
        """
        Returns the content of the document.

        :return: Document's content.
        :rtype: Dict
        """
        # YNotebook._get is a generator that yields while processing cells.
        # It is used in YNotebook.get and YNotebook.aget, the former just
        # runs it until completion and the latter inserts async checkpoints
        # in order to not block the event loop for too long for notebooks
        # with a lot of cells.
        for val in self._get(deduplicate):
            pass

        assert val is not None
        return val

    def _get(self, deduplicate: bool) -> Iterator[dict | None]:
        meta = self._ymeta.to_py()
        cast_all(meta, float, int)  # notebook coming from Yjs has e.g. nbformat as float
        cells = []
        seen_ids: dict[
            str, tuple[int, dict]
        ] = {}  # maps cell_id -> (index, cell converted to Python dict)

        for i in range(len(self._ycells)):
            yield None
            cell = self._cell_to_py(self._ycells[i], meta)
            cell_id = cell.get("id")

            if deduplicate and cell_id and cell_id in seen_ids:
                prev_index, prev_cell = seen_ids[cell_id]
                # Check if it's an exact duplicate
                if cell == prev_cell:
                    # Skip exact duplicates
                    continue
                else:
                    # Non-identical duplicate: assign a new ID
                    new_id = str(uuid4())
                    cell["id"] = new_id

                    # Update the ycell to persist the new ID for stable results
                    self._ycells[i]["id"] = new_id

                    # Find which fields differ
                    differing_fields = []
                    all_keys = set(cell.keys()) | set(prev_cell.keys())
                    for key in sorted(all_keys):
                        if cell.get(key) != prev_cell.get(key):
                            differing_fields.append(key)

                    # Emit warning
                    warnings.warn(
                        f"Non-unique cell ID '{cell_id}' used by non-identical cells detected. "
                        f"Corrected to '{new_id}'. Cells differ in {differing_fields}.",
                        UserWarning,
                        stacklevel=2,
                    )

                    seen_ids[new_id] = (i, cell)
            else:
                if deduplicate and cell_id:
                    seen_ids[cell_id] = (i, cell)

            cells.append(cell)

        yield dict(
            cells=cells,
            metadata=meta.get("metadata", {}),
            nbformat=int(meta.get("nbformat", 0)),
            nbformat_minor=int(meta.get("nbformat_minor", 0)),
        )

    def set(self, value: dict) -> None:
        """
        Sets the content of the document.

        :param value: The content of the document.
        :type value: Dict
        """
        # YNotebook._set is a generator that yields while processing cells.
        # It is used in YNotebook.set and YNotebook.aset, the former just
        # runs it until completion and the latter inserts async checkpoints
        # in order to not block the event loop for too long for notebooks
        # with a lot of cells.
        with self._ydoc.transaction():
            for _ in self._set(value):
                pass

    def _set(self, value: dict, delay_outputs_above_mb: float | None = None) -> Iterator[bool]:
        nb_without_cells = {key: value[key] for key in value.keys() if key != "cells"}
        nb = copy.deepcopy(nb_without_cells)
        cast_all(nb, int, float)  # Yjs expects numbers to be floating numbers

        meta = self._ymeta.to_py()
        nbformat_major = nb.get("nbformat", NBFORMAT_MAJOR_VERSION)
        nbformat_minor = nb.get("nbformat_minor", NBFORMAT_MINOR_VERSION)

        if meta.get("nbformat") != nbformat_major:
            self._ymeta["nbformat"] = nbformat_major

        if meta.get("nbformat_minor") != nbformat_minor:
            self._ymeta["nbformat_minor"] = nbformat_minor

        old_metadata = meta.get("metadata")
        metadata = nb.get("metadata", {})

        if metadata != old_metadata:
            metadata.setdefault("language_info", {"name": ""})
            metadata.setdefault("kernelspec", {"name": "", "display_name": ""})
            self._ymeta["metadata"] = Map(metadata)

        yield True  # notify that the notebook is initialized

        new_cells = value["cells"] or [
            {
                "cell_type": "code",
                "execution_count": None,
                # auto-created empty code cell without outputs ought be trusted
                "metadata": {"trusted": True},
                "outputs": [],
                "source": "",
                "id": str(uuid4()),
            }
        ]
        # Build dict of old cells by ID, keeping only the first occurrence of each ID
        # to handle the case where the stored doc already has duplicate IDs.
        old_ycells_by_id: dict[str, Map] = {}
        for ycell in self._ycells:
            yield False
            cell_id = ycell.get("id")
            if cell_id is not None and cell_id not in old_ycells_by_id:
                old_ycells_by_id[cell_id] = ycell

        for key in [k for k in self._ystate.keys() if k not in ("dirty", "path", "document_id")]:
            del self._ystate[key]

        new_cell_list: list[dict] = []
        delayed_outputs: list[list[dict[str, Any]] | None] = []
        retained_cells = set()

        # Determine cells to be retained
        for new_cell in new_cells:
            yield False
            cell_id = new_cell.get("id")
            if cell_id and (old_ycell := old_ycells_by_id.get(cell_id)):
                old_cell = self._cell_to_py(old_ycell, meta)
                if old_cell == new_cell:
                    new_cell_list.append(new_cell)
                    delayed_outputs.append(None)
                    retained_cells.add(cell_id)
                    continue
                prepared_cell, outputs = self._without_delayed_outputs(
                    new_cell, delay_outputs_above_mb
                )
                updated_granularly = self._update_cell(
                    old_cell=old_cell, new_cell=prepared_cell, old_ycell=old_ycell
                )

                if updated_granularly:
                    new_cell_list.append(prepared_cell)
                    delayed_outputs.append(outputs)
                    retained_cells.add(cell_id)
                    continue
                new_cell_list.append(prepared_cell)
                delayed_outputs.append(outputs)
                continue
            # New cell
            new_cell, outputs = self._without_delayed_outputs(new_cell, delay_outputs_above_mb)
            new_cell_list.append(new_cell)
            delayed_outputs.append(outputs)

        # First delete all non-retained cells and duplicates
        if not retained_cells:
            # fast path if no cells were retained
            self._ycells.clear()
        else:
            index = 0
            seen: set[str] = set()
            while True:
                yield False
                if index == len(self._ycells):
                    break
                old_ycell = self._ycells[index]
                cell_id = old_ycell.get("id")
                if cell_id is None or cell_id not in retained_cells or cell_id in seen:
                    self._ycells.pop(index)
                else:
                    seen.add(cell_id)
                    index += 1

        # Now reorder/insert cells to match new_cell_list
        for index, new_cell in enumerate(new_cell_list):
            yield False
            new_id = new_cell.get("id")

            # Fast path: correct cell already at this position
            if len(self._ycells) > index and self._ycells[index].get("id") == new_id:
                continue

            # Retained cell: find and move it into position
            if new_id is not None and new_id in retained_cells:
                # Linear scan to find the cell (O(n) per retained cell)
                for cur in range(index + 1, len(self._ycells)):
                    yield False
                    if self._ycells[cur].get("id") == new_id:
                        # Use delete+recreate instead of move() for yjs 13.x compatibility
                        # (yjs 13.x doesn't support the move operation that pycrdt generates)
                        del self._ycells[cur]
                        self._ycells.insert(index, self.create_ycell(new_cell))
                        break
                continue

            # New cell: insert at position
            self._ycells.insert(index, self.create_ycell(new_cell))

        # Remove any extra cells at the end
        del self._ycells[len(new_cell_list) :]

        for index, outputs in enumerate(delayed_outputs):
            if outputs is None:
                continue
            yield False
            self._set_ycell_outputs(self._ycells[index], outputs)

    def _without_delayed_outputs(
        self, cell: dict, delay_outputs_above_mb: float | None
    ) -> tuple[dict, list[dict[str, Any]] | None]:
        outputs = cell.get("outputs", [])
        if cell.get("cell_type") == "code" and self._outputs_should_be_delayed(
            outputs, delay_outputs_above_mb
        ):
            first_pass_cell = copy.deepcopy(cell)
            first_pass_cell["outputs"] = []
            return first_pass_cell, outputs
        return cell, None

    async def aget(self, deduplicate: bool = True) -> dict:
        """
        Returns the content of the document, yielding to the event loop often enough
        to not block it for too long.

        :param deduplicate: Whether to deduplicate cells with the same ID.
        :type deduplicate: bool
        :return: Document's content.
        :rtype: Dict
        """
        for val in self._get(deduplicate):
            await anyio.lowlevel.checkpoint()

        assert val is not None
        return val

    async def aset(self, value: dict) -> None:
        """
        Sets the content of the document, yielding to the event loop often enough
        to not block it for too long.

        :param value: The content of the document.
        :type value: Dict
        """
        with self._ydoc.transaction():
            for _ in self._set(value):
                await anyio.lowlevel.checkpoint()

    async def aset_progressively(
        self,
        value: dict,
        initialized: anyio.Event | asyncio.Event | None = None,
        finish: anyio.Event | asyncio.Event | None = None,
        delay_outputs_above_mb: float | None = None,
        **kwargs: Any,
    ) -> None:
        """
        Sets notebook content progressively in multiple transactions.

        :param value: The content of the notebook.
        :type value: Dict
        :param delay_outputs_above_mb: Size in MB above which code cell outputs
                                       should be delayed during progressive loading.
        :type delay_outputs_above_mb: float, optional
        :param initialized: An optional event to set when the notebook metada has been set.
        :type value: Event
        :param finish: An optional event set when to start setting the notebook cells.
        :type value: Event
        """
        if delay_outputs_above_mb is not None and delay_outputs_above_mb < 0:
            msg = "delay_outputs_above_mb must be greater than or equal to 0"
            raise ValueError(msg)

        gen = self._set(value, delay_outputs_above_mb)
        while True:
            done = False
            async with self._ydoc.transaction():
                try:
                    if next(gen) and initialized is not None:
                        initialized.set()
                        if finish is not None:
                            await finish.wait()
                except StopIteration:
                    done = True
            await anyio.lowlevel.checkpoint()
            if done:
                break

    def observe(self, callback: Callable[[str, Any], None]) -> None:
        """
        Subscribes to document changes.

        :param callback: Callback that will be called when the document changes.
        :type callback: Callable[[str, Any], None]
        """
        self.unobserve()
        self._subscriptions[self._ystate] = self._ystate.observe(partial(callback, "state"))
        self._subscriptions[self._ymeta] = self._ymeta.observe_deep(partial(callback, "meta"))
        self._subscriptions[self._ycells] = self._ycells.observe_deep(partial(callback, "cells"))

    def _update_cell(self, old_cell: dict, new_cell: dict, old_ycell: Map) -> bool:
        if old_cell == new_cell:
            return True
        # attempt to update cell granularly
        old_keys = set(old_cell.keys())
        new_keys = set(new_cell.keys())

        shared_keys = old_keys & new_keys
        removed_keys = old_keys - new_keys
        added_keys = new_keys - old_keys

        for key in shared_keys:
            if old_cell[key] != new_cell[key]:
                value = new_cell[key]
                if (
                    key == "outputs"
                    and value
                    and any(output.get("output_type") == "stream" for output in value)
                ):
                    # Outputs with stream require complex handling as they have
                    # the Text type nested inside; for now skip creating them.
                    # Clearing all outputs is fine.
                    return False

                if key in _CELL_KEY_TYPE_MAP:
                    if not isinstance(old_ycell.get(key), _CELL_KEY_TYPE_MAP[key]):
                        # if our assumptions about types do not hold, fall back to hard update
                        return False

        for key in added_keys:
            if key in _CELL_KEY_TYPE_MAP:
                # we hard-reload cells when keys that require nested types get added
                # to allow the frontend to connect observers; this could be changed
                # in the future, once frontends learn how to observe all changes
                return False

        for key in shared_keys:
            if old_cell[key] != new_cell[key]:
                value = new_cell[key]
                if key in _CELL_KEY_TYPE_MAP:
                    kind = _CELL_KEY_TYPE_MAP[key]
                    if kind == Text:
                        old_text: Text = old_ycell[key]
                        old_text.clear()
                        old_text += value
                    elif kind == Array:
                        old_array: Array = old_ycell[key]
                        old_array.clear()
                        old_array.extend(value)
                    elif kind == Map:
                        old_map: Map = old_ycell[key]
                        old_map.clear()
                        old_map.update(value)
                else:
                    old_ycell[key] = new_cell[key]

        for key in removed_keys:
            del old_ycell[key]

        for key in added_keys:
            old_ycell[key] = new_cell[key]
        return True
