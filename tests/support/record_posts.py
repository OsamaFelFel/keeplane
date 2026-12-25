"""Made-up posts in the shape of the pinned gateway's export. No Django."""

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, ArrayValue, KeyValue

ID = "0123456789abcdef" * 2


def value(item):
    if isinstance(item, AnyValue):
        return item
    if isinstance(item, bool):
        return AnyValue(bool_value=item)
    if isinstance(item, int):
        return AnyValue(int_value=item)
    if isinstance(item, float):
        return AnyValue(double_value=item)
    if isinstance(item, list):
        return AnyValue(array_value=ArrayValue(values=[value(v) for v in item]))
    return AnyValue(string_value=item)


def nested(depth):
    item = AnyValue(string_value="x")
    for _ in range(depth - 1):
        item = AnyValue(array_value=ArrayValue(values=[item]))
    return item


def attributes(request_id=ID, **changes):
    """A genuine record's attributes; a change of None drops a name."""
    found = {
        "gateway": "default/default",
        "listener": "keeplane-runtime",
        "route": "default/keeplane-chat",
        "endpoint": "provider.invalid:443",
        "http.request.method": "POST",
        "network.protocol.version": "1.1",
        "http.response.status_code": 200,
        "protocol": "llm",
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": "provider-model",
        "gen_ai.response.model": "answer-model",
        "gen_ai.response.id": "x",
        "gen_ai.response.finish_reasons": ["stop"],
        "agw.ai.original_model": "private",
        "gen_ai.usage.input_tokens": 11,
        "gen_ai.usage.output_tokens": 7,
        "agw.ai.usage.cost.total": "0.000138",
        "duration": "6ms",
        "url.scheme": "http",
        "server.port": 5000,
    }
    if request_id is not None:
        found["keeplane_request"] = request_id
    found.update({key.replace("__", "."): item for key, item in changes.items()})
    return [(key, item) for key, item in found.items() if item is not None]


def post(*records, time=0, body="POST 200", extra_resource=(), trace=b""):
    """The bytes of one export holding each list of (name, value) pairs."""
    message = ExportLogsServiceRequest()
    resource = message.resource_logs.add()
    for name, item in (("service.name", "agentgateway"), *extra_resource):
        resource.resource.attributes.append(KeyValue(key=name, value=value(item)))
    scope = resource.scope_logs.add()
    scope.scope.name = "agentgateway.access"
    for pairs in records:
        record = scope.log_records.add()
        record.time_unix_nano = time
        record.severity_text = "INFO"
        record.body.string_value = body
        record.trace_id = trace
        for name, item in pairs:
            record.attributes.append(KeyValue(key=name, value=value(item)))
    return message.SerializeToString()


def _field(number, content):
    """One length-delimited protobuf field."""
    size, length = len(content), bytearray()
    while True:
        length.append(size & 0x7F | (0x80 if size > 0x7F else 0))
        size >>= 7
        if not size:
            return bytes([number << 3 | 2]) + bytes(length) + content


def deep_post(depth):
    """One record with a value nested ``depth`` deep, encoded by hand.

    The library itself refuses to build one past its own limit.
    """
    item = _field(1, b"x")  # AnyValue.string_value
    for _ in range(depth - 1):
        item = _field(5, _field(1, item))  # array_value, its one value
    attribute = _field(1, b"deep") + _field(2, item)
    # attributes, log_records, scope_logs, resource_logs
    return _field(1, _field(2, _field(2, _field(6, attribute))))
