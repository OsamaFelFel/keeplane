"""Read agentgateway's access-log export: OTLP logs, protobuf over HTTP.

Imported only when request records are on. Only the attributes named below are
looked at. The log text, trace and span ids, resource, scope and severity are
never read, and no model name from a record is taken: those are the client's
text, the provider's parameter or the provider's answer.
"""

from datetime import datetime, timezone

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)

from request_records.reader import (
    CONTENT,
    ID_TEXT,
    MALFORMED,
    MAX_ATTRIBUTES,
    MAX_DEPTH,
    MAX_RECORDS,
    NO_ID,
    OVER_LIMIT,
    BadPost,
    Record,
    TooManyRecords,
    price,
    status,
    tokens,
)

ID = "keeplane_request"
PROVIDER = "gen_ai.provider.name"
PRICE = "agw.ai.usage.cost.total"
STATUS = "http.response.status_code"
TOKENS = {
    "gen_ai.usage.input_tokens": "input_tokens",
    "gen_ai.usage.output_tokens": "output_tokens",
    "gen_ai.usage.cache_read.input_tokens": "cache_read_tokens",
    "gen_ai.usage.cache_creation.input_tokens": "cache_creation_tokens",
    "gen_ai.usage.reasoning_tokens": "reasoning_tokens",
}
KEEP = frozenset({ID, PROVIDER, PRICE, STATUS, *TOKENS})
# What a genuine record also carries, dropped without a count.
IGNORE = frozenset(
    {
        "gateway",
        "listener",
        "route",
        "endpoint",
        "http.request.method",
        "network.protocol.version",
        "protocol",
        "gen_ai.operation.name",
        "gen_ai.request.model",
        "gen_ai.request.max_tokens",
        "gen_ai.request.temperature",
        "gen_ai.request.top_p",
        "gen_ai.request.seed",
        "gen_ai.request.frequency_penalty",
        "gen_ai.request.presence_penalty",
        "gen_ai.response.model",
        "gen_ai.response.id",
        "gen_ai.response.finish_reasons",
        "agw.ai.original_model",
        "agw.ai.time_to_first_token",
        "agw.ai.time_per_output_token",
        "agw.ai.usage.cost.input",
        "agw.ai.usage.cost.output",
        "agw.ai.usage.cost.cache",
        "agw.ai.usage.cost.reasoning",
        "agw.ai.usage.cost.pages",
        "agw.ai.usage.cost.audio",
        "duration",
        "url.scheme",
        "server.port",
        "retry.attempt",
        "reason",
        "error",
    }
)
# A record with one of these is refused whole. A setting that adds content
# chooses its own names, so this list cannot be complete: KEEP is the guard.
CONTENT_NAMES = frozenset(
    {
        "gen_ai.prompt",
        "gen_ai.completion",
        "gen_ai.input.messages",
        "gen_ai.output.messages",
        "gen_ai.system_instructions",
        "llm.prompt",
        "llm.completion",
        "request.body",
        "response.body",
    }
)
# The gateway's settings remove these; seeing one means they are not the
# expected ones, which is counted and is no reason to lose the numbers.
BASE_REMOVES = frozenset(
    {"src.addr", "http.path", "server.address", "client.address", "url.path"}
)
# The gateway's provider names Keeplane knows; its "custom" provider is how
# Keeplane connects an OpenAI-compatible server.
PROVIDERS = {
    "anthropic": "anthropic",
    "openai": "openai",
    "custom": "openai_compatible",
}


def read(body):
    """The records of one post; BadPost or TooManyRecords refuses all of it."""
    try:
        message = ExportLogsServiceRequest.FromString(body)
    except Exception:  # noqa: BLE001 - any failure to decode is a bad post
        raise BadPost from None
    records = []
    for resource in message.resource_logs:
        for scope in resource.scope_logs:
            for item in scope.log_records:
                if len(records) >= MAX_RECORDS:
                    raise TooManyRecords
                records.append(_record(item))
    return records


def _record(item):
    attributes = item.attributes
    if len(attributes) > MAX_ATTRIBUTES or any(_too_deep(a.value) for a in attributes):
        return Record(refusal=OVER_LIMIT)
    values, unknown, removed = {}, 0, 0
    names = [attribute.key for attribute in attributes]
    if len(set(names)) != len(names):
        return Record(refusal=MALFORMED)
    if CONTENT_NAMES.intersection(names):
        return Record(refusal=CONTENT)
    for attribute in attributes:
        if attribute.key in KEEP:
            values[attribute.key] = attribute.value
        elif attribute.key in BASE_REMOVES:
            removed += 1
        elif attribute.key not in IGNORE:
            unknown += 1
    if ID not in values:
        return Record(refusal=NO_ID)
    request_id = _text(values[ID])
    if request_id is None or not ID_TEXT.fullmatch(request_id):
        return Record(refusal=MALFORMED)
    cost = price(_text(values.get(PRICE)))
    return Record(
        request_id=request_id,
        provider=PROVIDERS.get(_text(values.get(PROVIDER)), "other"),
        price_usd=cost,
        status=status(_integer(values.get(STATUS))),
        time=_time(item.time_unix_nano),
        notes=("unknown_field",) * unknown
        + ("base_field",) * removed
        + (("price_unknown",) if cost is None else ()),
        **{field: tokens(_integer(values.get(name))) for name, field in TOKENS.items()},
    )


def _text(value):
    if value is None or value.WhichOneof("value") != "string_value":
        return None
    return value.string_value


def _integer(value):
    if value is None or value.WhichOneof("value") != "int_value":
        return None
    return value.int_value


def _too_deep(value, depth=1):
    if depth > MAX_DEPTH:
        return True
    kind = value.WhichOneof("value")
    if kind == "array_value":
        return any(_too_deep(v, depth + 1) for v in value.array_value.values)
    if kind == "kvlist_value":
        return any(_too_deep(v.value, depth + 1) for v in value.kvlist_value.values)
    return False


def _time(nanoseconds):
    if not nanoseconds:
        return None
    try:
        return datetime.fromtimestamp(nanoseconds / 1e9, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
