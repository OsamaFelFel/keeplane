"""Keeplane's log line for an answer Ask can't pass on holds none of its text."""

import logging

import pytest

from model_registry import chat


TEXT = "kpmark-" + "0" * 32


@pytest.mark.parametrize(
    "body,kind",
    [
        ({"detail": [{"input": TEXT}]}, "dict"),
        ([TEXT], "list"),
        ("refused: " + TEXT, "str"),
    ],
)
def test_the_line_names_the_kind_and_length_only(caplog, body, kind):
    with caplog.at_level(logging.WARNING, logger=chat.log.name):
        passed_on = chat._from_gateway(400, body, install=object())
    assert passed_on == {"error": chat.GATEWAY_FAILED}
    (line,) = [record.getMessage() for record in caplog.records]
    assert TEXT not in line
    assert f"400 with a body of kind {kind}, " in line
    assert line.endswith(" characters long")


def test_the_line_for_a_model_list_that_fails_holds_none_of_it(caplog, monkeypatch):
    class Gateway:
        def list_model_definitions(self):
            return 500, TEXT

    class Catalog:
        def get(self, model):
            return {"key_choice": "none"}

    monkeypatch.setattr(chat, "as_gateway", lambda value: value)
    with caplog.at_level(logging.WARNING, logger=chat.log.name):
        status, body = chat.ask_model(
            {"model": "one", "prompt": "Hi"}, Catalog(), Gateway(), None, object()
        )
    assert (status, body) == (503, {"error": chat.NOT_READY})
    (line,) = [record.getMessage() for record in caplog.records]
    assert line.endswith(f"500 with a body of kind str, {len(TEXT)} characters long")
