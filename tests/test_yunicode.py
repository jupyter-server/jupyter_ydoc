# Copyright (c) Jupyter Development Team.
# Distributed under the terms of the Modified BSD License.

import pytest
from pycrdt import TextEvent
from utils import ExpectedEvent

from jupyter_ydoc import YUnicode, yunicode


def test_set_no_op_if_unchanged():
    text = YUnicode()

    assert text.version == "1.0.0"

    text.set("test content")

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    model = text.get()

    # Call set with identical text
    text.set(model)

    # No changes should be observed at all
    assert changes == []


def test_set_granular_changes():
    text = YUnicode()

    text.set(
        "\n".join(
            [
                "Mary had a little lamb,",
                "Its fleece was white as snow.",
                "And everywhere that Mary went,",
                "The lamb was sure to go.",
            ]
        )
    )

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    # Call set with the bunny version
    text.set(
        "\n".join(
            [
                "Mary had a little bunny,",
                "Its fur was white as snow.",
                "And everywhere that Mary went,",
                "The bunny was sure to hop.",
            ]
        )
    )

    assert len(changes) == 1
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(
            TextEvent,
            delta=[
                # "Mary had a little <delete:lam>b"
                {"retain": 18},
                {"delete": 3},
                {"retain": 1},
                # "Mary had a little b<insert:unny>"
                {"insert": "unny"},
                # ",↵ Its f<delete:leece>"
                {"retain": 7},
                {"delete": 5},
                # ",↵ Its f<insert:ur>"
                {"insert": "ur"},
                # " was white as snow.↵"
                # "And everywhere that Mary went,↵"
                # "The <delete:lam>b"
                {"retain": 55},
                {"delete": 3},
                {"retain": 1},
                # "The b<insert:unny> was sure to"
                {"insert": "unny"},
                {"retain": 13},
                # "<delete:g><insert:h>o<insert:p>"
                {"delete": 1},
                {"insert": "h"},
                {"retain": 1},
                {"insert": "p"},
            ],
        )
    ]


def test_set_granular_append():
    text = YUnicode()

    text.set(
        "\n".join(
            [
                "Mary had a little lamb,",
                "Its fleece was white as snow.",
            ]
        )
    )

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    # append a line
    text.set(
        "\n".join(
            [
                "Mary had a little lamb,",
                "Its fleece was white as snow.",
                "And everywhere that Mary went,",
            ]
        )
    )

    # append one more line
    text.set(
        "\n".join(
            [
                "Mary had a little lamb,",
                "Its fleece was white as snow.",
                "And everywhere that Mary went,",
                "The lamb was sure to go.",
            ]
        )
    )

    assert len(changes) == 2
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(
            TextEvent, delta=[{"retain": 53}, {"insert": "\nAnd everywhere that Mary went,"}]
        ),
        ExpectedEvent(TextEvent, delta=[{"retain": 84}, {"insert": "\nThe lamb was sure to go."}]),
    ]


def test_set_hard_reload_if_very_different():
    text = YUnicode()

    text.set(
        "\n".join(
            [
                "Mary had a little lamb,",
                "Its fleece was white as snow.",
                "And everywhere that Mary went,",
                "The lamb was sure to go.",
            ]
        )
    )

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    # Call set with a very different nursery rhyme
    twinkle_lyrics = "\n".join(
        [
            "Twinkle, twinkle, little star,",
            "How I wonder what you are!",
            "Up above the world so high,",
            "Like a diamond in the sky.",
        ]
    )
    text.set(twinkle_lyrics)

    assert len(changes) == 1
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(TextEvent, delta=[{"delete": 109}, {"insert": twinkle_lyrics}])
    ]


@pytest.mark.timeout(30)
def test_set_fast_path_for_large_initial_content():
    text = YUnicode()

    # Simulate opening a large (1GB) text file from an empty document.
    large_content = "a" * (1024 * 1024 * 1024)
    text.set(large_content)

    assert text.get() == large_content


@pytest.mark.parametrize(
    "initial, updated, granular",
    [
        (
            # emojis swapped
            "I like security 🎨 but I really love painting 🔒",
            "I like security 🔒 but I really love painting 🎨",
            True,
        ),
        (
            # text changes, emojis stay in place
            "Here is a rocket: ⭐ and a star: 🚀",
            "Here is a star: ⭐ and a rocket: 🚀",
            True,
        ),
        (
            # change of text and emojis
            "Here are some happy faces: 😀😁😂",
            "Here are some sad faces: 😞😢😭",
            True,
        ),
        (
            # change of characters with combining marks
            "Combining characters: á é í ó ú",
            "Combining characters: ú ó í é á",
            True,
        ),
        (
            "Flags: 🇺🇸🇬🇧🇨🇦",
            "Flags: 🇨🇦🇬🇧🇺🇸",
            True,
        ),
        (
            # Emoji with skin tone modifiers
            "Waving hands: 👋👋🏻👋🏿",
            "Waving hands: 👋🏿👋🏻👋",
            False,  # overlapping grapheme clusters, should trigger hard reload
        ),
        (
            # Zero-width joiner sequences (family emoji)
            "A family 👨‍👩‍👧‍👦 (with two children)",
            "A family 👨‍👩‍👧 (with one child)",
            True,
        ),
        (
            # Mixed RTL/LTR text
            "Hello שלום world",
            "Hello עולם world",
            True,
        ),
        (
            # Zero-width characters
            "Word​break vs Word​​break",  # zero-width space
            "Word​​break vs Word​break",
            True,
        ),
        (
            # Keycap sequences
            "Numbers: 1️⃣2️⃣3️⃣",
            "Numbers: 3️⃣2️⃣1️⃣",
            True,
        ),
        (
            # Mixed emoji presentation styles
            "Text style: ☺︎ vs emoji style: ☺️",
            "Text style: ☹︎ vs emoji style: ☹️",
            True,
        ),
        (
            # NFD vs NFC normalization (é can be one or two codepoints)
            "Café" + "\u0301",  # e + combining acute accent at the end
            "Caff" + "\u0301",
            True,
        ),
        (
            # Emoji at boundaries
            "👋 middle text 🎉",
            "🎉 middle text 👋",
            True,
        ),
        (
            # Consecutive emoji with different byte lengths
            "Grinning face + a flag 😀🏴",
            "Grinning face + a flag 🏴😀",
            False,  # overlapping grapheme clusters, should trigger hard reload
        ),
        (
            # Japanese characters
            "こんにちは世界",
            "こんにちは地球",
            True,
        ),
        (
            # Julia math operators
            "x ∈ [1, 2, 3] && y ≥ 0",
            "x ∉ [1, 2, 3] || y ≤ 0",
            True,
        ),
    ],
)
def test_multibyte_unicode(initial, updated, granular):
    text = YUnicode()
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    text.set(updated)

    assert len(changes) == 1
    source_events = [e for t, e in changes if t == "source"]

    expected_min_delta_length = 3 if granular else 2

    assert len(source_events[0].delta) >= expected_min_delta_length
    assert text.get() == updated


@pytest.mark.timeout(5)
def test_set_large_file_append():
    text = YUnicode()
    lines = [
        f"2026-04-06 12:00:{i % 60:02d} INFO worker-{i % 17} processed item {i} status=ok\n"
        for i in range(30000)
    ]
    initial = "".join(lines)
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    appended = "2026-04-06 12:01:00 INFO worker-0 processed item 30000 status=ok\n"
    updated = initial + appended
    text.set(updated)

    assert text.get() == updated
    assert len(changes) == 1
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(
            TextEvent,
            delta=[{"retain": len(initial.encode("utf-8"))}, {"insert": appended}],
        )
    ]


@pytest.mark.timeout(5)
def test_set_large_file_localized_edit():
    text = YUnicode()
    lines = [
        f"2026-04-06 12:00:{i % 60:02d} INFO worker-{i % 17} processed item {i} status=ok\n"
        for i in range(30000)
    ]
    initial = "".join(lines)
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    lines[15000] = "2026-04-06 12:00:00 ERROR worker-0 failed item 15000 status=err\n"
    updated = "".join(lines)
    text.set(updated)

    assert text.get() == updated
    assert len(changes) == 1
    source_events = [e for t, e in changes if t == "source"]
    # Granular edit retains the large prefix instead of doing a full clear+insert
    assert "retain" in source_events[0].delta[0]


@pytest.mark.timeout(5)
def test_set_large_file_non_contiguous_edits_does_not_hang():
    text = YUnicode()
    lines = [
        f"2026-04-06 12:00:{i % 60:02d} INFO worker-{i % 17} processed item {i} status=ok\n"
        for i in range(30000)
    ]
    initial = "".join(lines)
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    lines[0] = "START_CHANGED\n"
    lines[-1] = "END_CHANGED\n"
    updated = "".join(lines)
    text.set(updated)

    assert text.get() == updated
    assert len(changes) == 1
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(
            TextEvent,
            delta=[{"delete": len(initial.encode("utf-8"))}, {"insert": updated}],
        )
    ]


def test_bounded_sequence_matcher_raises_on_budget_exceeded():
    matcher = yunicode._BoundedSequenceMatcher(
        a=b"abcdefghij" * 20,
        b=b"abcdefghij" * 20,
        max_operations=10,
    )
    with pytest.raises(yunicode._DiffLimitExceeded):
        matcher.get_matching_blocks()


def test_set_bounded_diff_fallback_hard_reload(monkeypatch):
    monkeypatch.setattr(yunicode, "MAX_DIFF_OPERATIONS", 5)
    text = YUnicode()
    initial = "alpha beta gamma delta epsilon"
    updated = "ALPHA beta gamma delta EPSILON"
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)
    text.set(updated)

    assert text.get() == updated
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(
            TextEvent,
            delta=[{"delete": len(initial.encode("utf-8"))}, {"insert": updated}],
        )
    ]


def test_set_bounded_diff_fallback_preserves_common_prefix_and_suffix(monkeypatch):
    monkeypatch.setattr(yunicode, "MAX_DIFF_OPERATIONS", 5)
    text = YUnicode()
    prefix = "shared prefix " * 10
    suffix = " shared suffix" * 10
    initial = f"{prefix}old middle val{suffix}"
    updated = f"{prefix}new center txt{suffix}"
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)
    text.set(updated)

    assert text.get() == updated
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(
            TextEvent,
            delta=[
                {"retain": len(prefix.encode("utf-8"))},
                {"delete": len(b"old middle val")},
                {"insert": "new center txt"},
            ],
        )
    ]


def test_set_middle_span_fallback_when_exceeding_max_diff_bytes(monkeypatch):
    monkeypatch.setattr(yunicode, "MAX_DIFF_BYTES", 10)
    text = YUnicode()
    prefix = "P" * 50
    suffix = "S" * 50
    initial = f"{prefix}0123456789abcdef{suffix}"
    updated = f"{prefix}fedcba9876543210{suffix}"
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)
    text.set(updated)

    assert text.get() == updated
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(
            TextEvent,
            delta=[
                {"retain": 50},
                {"delete": 16},
                {"insert": "fedcba9876543210"},
            ],
        )
    ]


def test_set_empty_single_byte_and_clear_prepend_delete():
    text = YUnicode()
    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)

    # Empty -> empty no-op
    text.set("")
    assert changes == []

    # Empty -> non-empty
    text.set("a")
    assert text.get() == "a"

    # Single-byte replace
    text.set("b")
    assert text.get() == "b"

    # Set baseline, then pure prepend, middle delete, and clear to empty
    text.set("hello world")
    changes.clear()

    text.set("say hello world")
    assert text.get() == "say hello world"

    text.set("say world")
    assert text.get() == "say world"

    text.set("")
    assert text.get() == ""

    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(TextEvent, delta=[{"insert": "say "}]),
        ExpectedEvent(TextEvent, delta=[{"retain": 4}, {"delete": 6}]),
        ExpectedEvent(TextEvent, delta=[{"delete": 9}]),
    ]


@pytest.mark.parametrize(
    "initial, updated, expected_delta",
    [
        # Prefix boundary inside 4-byte UTF-8 emojis sharing first 3 bytes (\xf0\x9f\x8e)
        ("prefix 🎉 suffix", "prefix 🎊 suffix", None),
        # Suffix boundary inside 2-byte UTF-8 chars sharing last byte (\xa1)
        ("abc\u00e1xyz", "def\u0121xyz", None),
        # Prefix boundary inside 3-byte CJK chars sharing first 2 bytes (\xe4\xb8)
        ("prefix 中 suffix", "prefix 串 suffix", None),
        # Suffix boundary inside 3-byte CJK chars sharing trailing byte (\xad)
        ("a\u4e2db", "c\u4e6db", None),
        # Adjacent emojis sharing prefix bytes, pure insertion between them
        ("🎉🎊", "🎉🎈🎊", [{"retain": 4}, {"insert": "🎈"}]),
        # Adjacent multibyte chars sharing suffix bytes, pure deletion
        ("a\u00e1b\u0121c", "a\u0121c", [{"retain": 1}, {"delete": 3}]),
    ],
)
def test_prefix_suffix_utf8_boundaries(initial, updated, expected_delta):
    text = YUnicode()
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)
    text.set(updated)

    assert text.get() == updated
    if expected_delta is not None:
        source_events = [e for t, e in changes if t == "source"]
        assert source_events == [ExpectedEvent(TextEvent, delta=expected_delta)]


def test_prefix_suffix_across_chunk_boundary():
    text = YUnicode()
    # Place a 4-byte emoji diff right across the 65536-byte chunk boundary
    prefix = "x" * 65535
    suffix = "y" * 65535
    initial = f"{prefix}🎉{suffix}"
    updated = f"{prefix}🎊{suffix}"
    text.set(initial)

    changes = []

    def record_changes(topic, event):
        changes.append((topic, event))  # pragma: nocover

    text.observe(record_changes)
    text.set(updated)

    assert text.get() == updated
    source_events = [e for t, e in changes if t == "source"]
    assert source_events == [
        ExpectedEvent(
            TextEvent,
            delta=[{"retain": 65535}, {"delete": 4}, {"insert": "🎊"}],
        )
    ]
