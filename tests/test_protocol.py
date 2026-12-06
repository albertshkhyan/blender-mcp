import json

import pytest

from blender_mcp.protocol import (
    MAX_MESSAGE_BYTES,
    ProtocolError,
    decode_message,
    encode_message,
)


def test_round_trip_preserves_unicode_and_embedded_newlines() -> None:
    payload = {"type": "create_object", "params": {"name": "Խորանարդ", "note": "a\nb"}}
    encoded = encode_message(payload)

    assert encoded.endswith(b"\n")
    assert encoded.count(b"\n") == 1
    assert decode_message(encoded) == payload


def test_decode_rejects_non_object() -> None:
    with pytest.raises(ProtocolError, match="JSON object"):
        decode_message(b"[1, 2, 3]\n")


def test_decode_rejects_invalid_json() -> None:
    with pytest.raises(ProtocolError, match="not valid JSON"):
        decode_message(b"{]\n")


def test_encode_rejects_nan() -> None:
    with pytest.raises(ProtocolError, match="not JSON serializable"):
        encode_message({"value": float("nan")})


def test_encode_rejects_oversized_payload() -> None:
    payload = {"code": "x" * (MAX_MESSAGE_BYTES + 1)}
    with pytest.raises(ProtocolError, match="size limit"):
        encode_message(payload)


def test_encoded_text_is_utf8_json() -> None:
    encoded = encode_message({"type": "ping", "params": {}})
    assert json.loads(encoded.decode("utf-8")) == {"type": "ping", "params": {}}
