"""The reader of agentgateway's export. Cases RR-01 to RR-05 in request-records-cases.md.

Needs neither Django nor a database: the image job also runs this file inside
the built app image, where protobuf is its pure-Python version.
"""

import os
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest
from google.protobuf.internal import api_implementation
from integrations.gateway.agentgateway import record_reader
from integrations.gateway.agentgateway.record_reader import read
from request_records import reader

from tests.support.record_posts import ID, attributes, deep_post, nested, post

CAPTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/request-records/agentgateway-1.8.1-post.bin"
)
MEBIBYTE = 1024 * 1024


def one(**changes):
    [record] = read(post(attributes(**changes)))
    return record


def test_rr_01_the_pinned_gateways_own_post_is_read():
    [record] = read(CAPTURE.read_bytes())
    assert record.refusal is None
    assert record.request_id == "00000000000000000012360000000000"
    # Its provider was the gateway's "custom": an OpenAI-compatible server.
    assert record.provider == "openai_compatible"
    assert (record.input_tokens, record.output_tokens, record.status) == (11, 7, 200)
    assert record.cache_read_tokens is record.reasoning_tokens is None
    assert record.price_usd is None and record.notes == ("price_unknown",)


def test_rr_01_the_log_text_and_trace_are_never_taken():
    [record] = read(post(attributes(), body="POST 200", trace=b"\xab" * 16))
    assert record.refusal is None and record.notes == ()
    assert "POST" not in repr(record) and "abab" not in repr(record)


def test_rr_02_every_kept_value_is_bounded_and_never_zero_when_unknown():
    record = one(
        gen_ai__usage__cache_read__input_tokens=4,
        gen_ai__usage__cache_creation__input_tokens=3,
        gen_ai__usage__reasoning_tokens=20,
    )
    assert record.price_usd == Decimal("0.0001380000")
    assert (record.cache_read_tokens, record.cache_creation_tokens) == (4, 3)
    # Reasoning is kept as sent, even past the output count, and never added.
    assert (record.output_tokens, record.reasoning_tokens) == (7, 20)
    for bad in (-1, 10_000_001, 1.5, float("nan"), float("inf"), "11", True):
        record = one(gen_ai__usage__input_tokens=bad)
        assert record.refusal is None and record.input_tokens is None, bad
    assert one(gen_ai__usage__input_tokens=0).input_tokens == 0
    for bad in (99, 600, -200, "200", float("inf")):
        assert one(http__response__status_code=bad).status is None, bad
    assert one(http__response__status_code=None).status is None
    assert one(agw__ai__usage__cost__total="10000").price_usd == 10_000


@pytest.mark.parametrize(
    "text",
    ["-1", "NaN", "Infinity", "1e9", "10000.01", "0x10", " 1", "1.", ".5", "",
     "0." + "1" * 40, "9" * 5000, "١", 0.5, 1, None],
)
def test_rr_02_a_price_that_is_not_a_small_plain_number_is_not_known(text):
    record = one(agw__ai__usage__cost__total=text)
    assert record.refusal is None and record.price_usd is None
    assert "price_unknown" in record.notes


def test_rr_02_providers_are_known_kinds_only():
    for sent, kept in (("anthropic", "anthropic"), ("openai", "openai"),
                       ("custom", "openai_compatible"), ("CANARY", "other"),
                       (7, "other"), (None, "other")):
        assert one(gen_ai__provider__name=sent).provider == kept, sent


def test_rr_03_three_lists_of_names():
    assert not record_reader.KEEP & record_reader.IGNORE
    assert not (record_reader.KEEP | record_reader.IGNORE) & record_reader.CONTENT_NAMES
    assert one(**{name.replace(".", "__"): "x" for name in ("error", "reason")}).notes == ()
    record = one(CANARY_name="CANARY", another="CANARY")
    assert record.refusal is None and record.notes == ("unknown_field",) * 2
    assert "CANARY" not in repr(record)
    removed = one(**{name.replace(".", "__"): "CANARY" for name in record_reader.BASE_REMOVES})
    assert removed.refusal is None and removed.notes == ("base_field",) * 5
    assert removed.input_tokens == 11 and "CANARY" not in repr(removed)


@pytest.mark.parametrize("name", sorted(record_reader.CONTENT_NAMES))
def test_rr_04_a_content_name_refuses_the_record(name):
    record = one(**{name.replace(".", "__"): "CANARY-PROMPT"})
    assert record == reader.Record(refusal=reader.CONTENT)


def test_rr_04_the_other_refusals():
    assert read(post(attributes(request_id=None)))[0].refusal == reader.NO_ID
    for bad in (ID.upper(), ID[:-1], ID + "0", ID + "\n", 7, ""):
        assert read(post(attributes(request_id=bad)))[0].refusal == reader.MALFORMED, bad
    twice = attributes() + [("gen_ai.usage.input_tokens", 1)]
    assert read(post(twice))[0].refusal == reader.MALFORMED
    many = attributes() + [(f"n{i}", 1) for i in range(64)]
    assert read(post(many))[0].refusal == reader.OVER_LIMIT
    assert one(extra=nested(10)).refusal is None
    assert one(extra=nested(11)).refusal == reader.OVER_LIMIT
    # One bad record does not lose the others.
    good, bad = read(post(attributes(), attributes(request_id=None)))
    assert (good.refusal, bad.refusal) == (None, reader.NO_ID)


@pytest.mark.parametrize(
    "body",
    [b"\xff" * 64, b'{"resourceLogs": []}', CAPTURE.read_bytes()[:-3],
     deep_post(5000)],
    ids=["noise", "json", "cut", "nesting-5000"],
)
def test_rr_05_a_body_that_is_not_an_export_is_refused_without_its_text(body):
    with pytest.raises(reader.BadPost) as refused:
        read(body)
    assert str(refused.value) == "" and refused.value.__cause__ is None


def test_rr_05_a_post_of_more_than_600_records_is_refused():
    assert len(read(post(*[attributes()] * 600))) == 600
    with pytest.raises(reader.TooManyRecords):
        read(post(*[attributes()] * 601))
    assert read(b"") == []


def worst_posts():
    """The posts of at most 1 MiB that cost the most to decode."""
    small = post(*[[("a", 1)] * 1] * 600, body="")
    wide = post([(f"{i:x}", 1) for i in range(75_000)])
    deep = post(*[[(str(i), nested(40)) for i in range(20)]] * 60)
    full = post(*[attributes() + [(f"x{i}", "y" * 40) for i in range(20)]] * 512)
    empty_values = post([("a", [""] * 250_000)])
    return {name: body for name, body in {
        "small": small, "wide": wide, "deep": deep, "full": full,
        "empty-values": empty_values}.items() if len(body) <= MEBIBYTE}


def test_rr_05_the_worst_posts_are_read_or_refused_while_other_threads_run():
    longest, stop = [0.0], threading.Event()

    def tick():
        last = time.monotonic()
        while not stop.is_set():
            time.sleep(0.001)
            now = time.monotonic()
            longest[0], last = max(longest[0], now - last), now

    thread = threading.Thread(target=tick)
    thread.start()
    try:
        worst = worst_posts()
        assert set(worst) == {"small", "wide", "deep", "full", "empty-values"}
        assert min(len(worst["wide"]), len(worst["empty-values"])) > 900_000
        for name, body in worst.items():
            started = time.monotonic()
            try:
                read(body)
            except (reader.BadPost, reader.TooManyRecords):
                pass
            seconds = time.monotonic() - started
            print(f"{name}: {len(body)} bytes read in {seconds:.3f} s")
            # The receiver's whole answer must fit in 8 seconds.
            assert seconds < 8, name
    finally:
        stop.set()
        thread.join()
    print(f"longest pause of another thread: {longest[0]:.3f} s")
    assert longest[0] < 2


def test_rr_05_the_image_reads_with_the_pure_python_protobuf():
    kind = api_implementation.Type()
    if os.environ.get("KEEPLANE_EXPECT_PURE_PROTOBUF") == "1":
        assert kind == "python"
    print(f"protobuf implementation: {kind}")
