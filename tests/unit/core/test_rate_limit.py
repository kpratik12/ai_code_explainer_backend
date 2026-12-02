"""Rate-limit key derivation from X-Real-IP."""

import pytest
from fastapi import Request

from app.core.rate_limit import client_key

PEER_HOST = "10.0.0.9"


def _request(real_ip: str | None) -> Request:
    headers = [] if real_ip is None else [(b"x-real-ip", real_ip.encode())]
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": headers,
            "client": (PEER_HOST, 54321),
        }
    )


@pytest.mark.parametrize(
    ("real_ip", "expected"),
    [
        ("1.2.3.4", "1.2.3.4"),
        ("1.2.3.4:5678", "1.2.3.4"),
        ("2001:db8::1:443", "2001:db8::1"),
        ("[2001:db8::1]:443", "2001:db8::1"),
        ("2001:db8::1", "2001:db8::1"),
    ],
)
def test_client_key_uses_x_real_ip_without_port(real_ip: str, expected: str) -> None:
    assert client_key(_request(real_ip)) == expected


@pytest.mark.parametrize("real_ip", [None, "", "   "])
def test_client_key_falls_back_to_peer_address_without_header(real_ip: str | None) -> None:
    assert client_key(_request(real_ip)) == PEER_HOST
