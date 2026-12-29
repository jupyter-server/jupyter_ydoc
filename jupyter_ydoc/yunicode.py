# Copyright (c) Jupyter Development Team.
# Distributed under the terms of the Modified BSD License.

from collections.abc import Callable, Sequence
from difflib import Match, SequenceMatcher
from functools import partial
from typing import Any

from pycrdt import Awareness, Doc, Text

from .ybasedoc import YBaseDoc

# Heuristic threshold as recommended in difflib documentation
SIMILARITY_THREESHOLD = 0.6

# Upper bounds to keep difflib.SequenceMatcher from blocking the event loop
# on large or repetitive non-contiguous modifications.
MAX_DIFF_BYTES = 1024 * 1024  # 1 MiB for the differing middle span
MAX_DIFF_OPERATIONS = 1_000_000


class _DiffLimitExceeded(Exception):
    """Raised when bounded SequenceMatcher exceeds its operation budget."""


class _BoundedSequenceMatcher(SequenceMatcher):
    """SequenceMatcher subclass that caps matching work to prevent O(n * m) hangs."""

    a: bytes
    b: bytes
    b2j: dict[int, list[int]]
    bjunk: set[int]

    def __init__(
        self,
        a: bytes,
        b: bytes,
        *,
        max_operations: int = MAX_DIFF_OPERATIONS,
    ) -> None:
        super().__init__(a=a, b=b)
        self._remaining_operations = max_operations

    def find_longest_match(
        self,
        alo: int = 0,
        ahi: int | None = None,
        blo: int = 0,
        bhi: int | None = None,
    ) -> Match:
        a, b, b2j, isbjunk = self.a, self.b, self.b2j, self.bjunk.__contains__
        if ahi is None:
            ahi = len(a)
        if bhi is None:
            bhi = len(b)
        besti, bestj, bestsize = alo, blo, 0
        j2len: dict[int, int] = {}
        nothing: list[int] = []
        remaining = self._remaining_operations
        for i in range(alo, ahi):
            j2lenget = j2len.get
            newj2len: dict[int, int] = {}
            indices = b2j.get(a[i], nothing)
            remaining -= len(indices) + 1
            if remaining < 0:
                self._remaining_operations = 0
                raise _DiffLimitExceeded
            for j in indices:
                if j < blo:
                    continue
                if j >= bhi:
                    break
                k = newj2len[j] = j2lenget(j - 1, 0) + 1
                if k > bestsize:
                    besti, bestj, bestsize = i - k + 1, j - k + 1, k
            j2len = newj2len
        self._remaining_operations = remaining

        while (
            besti > alo
            and bestj > blo
            and not isbjunk(b[bestj - 1])
            and a[besti - 1] == b[bestj - 1]
        ):
            besti, bestj, bestsize = besti - 1, bestj - 1, bestsize + 1
        while (
            besti + bestsize < ahi
            and bestj + bestsize < bhi
            and not isbjunk(b[bestj + bestsize])
            and a[besti + bestsize] == b[bestj + bestsize]
        ):
            bestsize += 1

        while (
            besti > alo and bestj > blo and isbjunk(b[bestj - 1]) and a[besti - 1] == b[bestj - 1]
        ):
            besti, bestj, bestsize = besti - 1, bestj - 1, bestsize + 1
        while (
            besti + bestsize < ahi
            and bestj + bestsize < bhi
            and isbjunk(b[bestj + bestsize])
            and a[besti + bestsize] == b[bestj + bestsize]
        ):
            bestsize += 1

        return Match(besti, bestj, bestsize)


class YUnicode(YBaseDoc):
    """
    Extends :class:`YBaseDoc`, and represents a plain text document, encoded as UTF-8.

    Schema:

    .. code-block:: json

        {
            "state": YMap,
            "source": YText
        }
    """

    def __init__(self, ydoc: Doc | None = None, awareness: Awareness | None = None):
        """
        Constructs a YUnicode.

        :param ydoc: The :class:`pycrdt.Doc` that will hold the data of the document, if provided.
        :type ydoc: :class:`pycrdt.Doc`, optional.
        :param awareness: The :class:`pycrdt.Awareness` that shares non persistent data
                          between clients.
        :type awareness: :class:`pycrdt.Awareness`, optional.
        """
        super().__init__(ydoc, awareness)
        self._ysource: Text = self._ydoc.get("source", type=Text)
        self.undo_manager.expand_scope(self._ysource)

    @property
    def version(self) -> str:
        """
        Returns the version of the document.

        :return: Document's version.
        :rtype: str
        """
        return "1.0.0"

    def get(self) -> str:
        """
        Returns the content of the document.

        :return: Document's content.
        :rtype: str
        """
        return str(self._ysource)

    def set(self, value: str) -> None:
        """
        Sets the content of the document.

        :param value: The content of the document.
        :type value: str
        """
        _set_text(self._ydoc, self._ysource, value)

    def observe(self, callback: Callable[[str, Any], None]) -> None:
        """
        Subscribes to document changes.

        :param callback: Callback that will be called when the document changes.
        :type callback: Callable[[str, Any], None]
        """
        self.unobserve()
        self._subscriptions[self._ystate] = self._ystate.observe(partial(callback, "state"))
        self._subscriptions[self._ysource] = self._ysource.observe(partial(callback, "source"))


def _set_text(ydoc: Doc, ysource: Text, value: str) -> None:
    """Update a text using granular changes where practical."""
    old_value = str(ysource)
    if old_value == value:
        # no-op if the values are already the same,
        # to avoid side-effects such as cursor jumping to the top
        return

    # Fast path for first load: avoid expensive byte diffing when the
    # document has no content yet (e.g. opening very large text files).
    if not old_value and value:
        ysource += value
        return

    if not value:
        ysource.clear()
        return

    before_bytes = old_value.encode("utf-8")
    after_bytes = value.encode("utf-8")

    prefix_len = _find_common_prefix_length(before_bytes, after_bytes)
    suffix_len = _find_common_suffix_length(before_bytes, after_bytes, prefix_len)

    before_mid_end = len(before_bytes) - suffix_len
    after_mid_end = len(after_bytes) - suffix_len
    before_mid_len = before_mid_end - prefix_len
    after_mid_len = after_mid_end - prefix_len

    with ydoc.transaction():
        # Fast path for pure insertion (including log-file appends) and pure deletion.
        if before_mid_len == 0:
            inserted = after_bytes[prefix_len:after_mid_end].decode("utf-8")
            if suffix_len == 0:
                ysource += inserted
            else:
                ysource.insert(prefix_len, inserted)
            return

        if after_mid_len == 0:
            del ysource[prefix_len:before_mid_end]
            return

        total_bytes = len(before_bytes) + len(after_bytes)
        unchanged_bytes = prefix_len + suffix_len
        unchanged_ratio = 2.0 * unchanged_bytes / total_bytes
        max_possible_ratio = (
            2.0 * (unchanged_bytes + min(before_mid_len, after_mid_len)) / total_bytes
        )

        operations: Sequence[tuple[str, int, int, int, int]] | None = None
        before_mid = b""
        after_mid = b""
        if (
            max_possible_ratio >= SIMILARITY_THREESHOLD
            and before_mid_len <= MAX_DIFF_BYTES
            and after_mid_len <= MAX_DIFF_BYTES
        ):
            before_mid = before_bytes[prefix_len:before_mid_end]
            after_mid = after_bytes[prefix_len:after_mid_end]
            matcher = _BoundedSequenceMatcher(
                a=before_mid,
                b=after_mid,
                max_operations=MAX_DIFF_OPERATIONS,
            )
            try:
                mid_matches = sum(block.size for block in matcher.get_matching_blocks())
                total_ratio = 2.0 * (unchanged_bytes + mid_matches) / total_bytes
                if total_ratio >= SIMILARITY_THREESHOLD:
                    operations = matcher.get_opcodes()
            except _DiffLimitExceeded:
                operations = None

        if operations is not None:
            # Fix byte ranges and check for problematic overlaps
            fixed_operations = []
            prev_end = 0
            prev_tag = None
            has_overlap = False

            for tag, i1, i2, j1, j2 in operations:
                # Fix byte ranges to proper UTF-8 character boundaries
                i1_fixed, i2_fixed = _fix_byte_range_to_char_boundary(before_mid, i1, i2)
                j1_fixed, j2_fixed = _fix_byte_range_to_char_boundary(after_mid, j1, j2)

                # Check if this operation overlaps with the previous one
                # which can happen with grapheme clusters (emoji + modifiers, etc.)
                if i1_fixed < prev_end and prev_tag != "equal":
                    has_overlap = True
                    break

                prev_end = i2_fixed
                prev_tag = tag
                fixed_operations.append((tag, i1_fixed, i2_fixed, j1_fixed, j2_fixed))

            if not has_overlap:
                # Apply granular operations shifted by prefix_len
                offset = prefix_len
                for tag, i1, i2, j1, j2 in fixed_operations:
                    match tag:
                        case "replace":
                            ysource[i1 + offset : i2 + offset] = after_mid[j1:j2].decode("utf-8")
                            offset += (j2 - j1) - (i2 - i1)
                        case "delete":
                            del ysource[i1 + offset : i2 + offset]
                            offset -= i2 - i1
                        case "insert":
                            ysource.insert(i1 + offset, after_mid[j1:j2].decode("utf-8"))
                            offset += j2 - j1
                        case "equal":
                            pass
                        case _:
                            raise ValueError(f"Unknown tag '{tag}' in sequence matcher")
                return

        # Fallback: if the common prefix + suffix already preserve most of the document,
        # replace only the differing middle span instead of hard-reloading everything.
        if unchanged_ratio >= SIMILARITY_THREESHOLD:
            ysource[prefix_len:before_mid_end] = after_bytes[prefix_len:after_mid_end].decode(
                "utf-8"
            )
        else:
            # for very different strings, just replace the whole content;
            # this avoids generating a huge number of operations
            ysource.clear()
            ysource += value


def _find_common_prefix_length(a: bytes, b: bytes) -> int:
    """Find the byte length of the longest common UTF-8 character-aligned prefix."""
    limit = min(len(a), len(b))
    if limit == 0:
        return 0

    mv_a = memoryview(a)
    mv_b = memoryview(b)

    chunk_size = 65536
    pos = 0
    while (
        pos + chunk_size <= limit and mv_a[pos : pos + chunk_size] == mv_b[pos : pos + chunk_size]
    ):
        pos += chunk_size

    lo = pos
    hi = min(pos + chunk_size, limit)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if mv_a[lo:mid] == mv_b[lo:mid]:
            lo = mid
        else:
            hi = mid - 1
    prefix_len = lo

    while prefix_len > 0 and (
        (prefix_len < len(a) and _is_utf8_continuation_byte(a[prefix_len]))
        or (prefix_len < len(b) and _is_utf8_continuation_byte(b[prefix_len]))
    ):
        prefix_len -= 1

    return prefix_len


def _find_common_suffix_length(a: bytes, b: bytes, prefix_len: int) -> int:
    """Find the byte length of the longest common UTF-8 character-aligned suffix."""
    la, lb = len(a), len(b)
    limit = min(la, lb) - prefix_len
    if limit <= 0:
        return 0

    mv_a = memoryview(a)
    mv_b = memoryview(b)

    chunk_size = 65536
    pos = 0
    while (
        pos + chunk_size <= limit
        and mv_a[la - pos - chunk_size : la - pos] == mv_b[lb - pos - chunk_size : lb - pos]
    ):
        pos += chunk_size

    lo = pos
    hi = min(pos + chunk_size, limit)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if mv_a[la - mid : la - lo] == mv_b[lb - mid : lb - lo]:
            lo = mid
        else:
            hi = mid - 1
    suffix_len = lo

    while suffix_len > 0 and (
        _is_utf8_continuation_byte(a[la - suffix_len])
        or _is_utf8_continuation_byte(b[lb - suffix_len])
    ):
        suffix_len -= 1

    return suffix_len


def _is_utf8_continuation_byte(byte: int) -> bool:
    """Check if a byte is a UTF-8 continuation byte (10xxxxxx)."""
    return (byte & 0xC0) == 0x80


def _fix_byte_range_to_char_boundary(data: bytes, start: int, end: int) -> tuple[int, int]:
    """
    Adjust byte indices to proper UTF-8 character boundaries.

    :param data: The byte data.
    :param start: The start byte index.
    :param end: The end byte index.
    :return: A tuple of (adjusted_start, adjusted_end).
    """
    # Move start backward to the beginning of a UTF-8 character
    while start > 0 and start < len(data) and _is_utf8_continuation_byte(data[start]):
        start -= 1

    # Move end forward to the end of a UTF-8 character
    while end < len(data) and _is_utf8_continuation_byte(data[end]):
        end += 1

    return start, end
