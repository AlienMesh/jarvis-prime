"""
wol.py — Wake-on-LAN dispatcher for Node Gamma.

The pipelines container can't reliably send UDP broadcasts because Docker
bridge networks silently drop them. So instead, this module POSTs a wake
request to a host-side helper listening on a Unix domain socket
(/run/jarvis-wol/wol.sock, mounted into the container as a volume).

The helper sends the magic packet from the host's network stack — same
place where it works when run by hand. The helper is socket-activated
by systemd, so there's no daemon process running while idle.

Public API is unchanged: wake_and_wait_stream() still yields
(status_string, WakeResult_or_None) tuples for the orchestrator to
stream to the UI.
"""

from __future__ import annotations

import http.client
import json
import logging
import socket
import time
from dataclasses import dataclass
from typing import Optional

import requests

logger = logging.getLogger("JarvisWoL")

HELPER_SOCKET_PATH = "/run/jarvis-wol/wol.sock"
HELPER_TIMEOUT_S = 5.0


@dataclass
class WakeResult:
    sent: bool
    awoke: bool
    elapsed_seconds: float
    packets_sent: int
    error: Optional[str] = None


# -- Unix-socket HTTP client ---------------------------------------
class _UnixHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection variant that talks over a Unix domain socket."""

    def __init__(self, socket_path: str, timeout: float = HELPER_TIMEOUT_S):
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def _call_helper(mac: str, broadcasts: list, ports: tuple) -> dict:
    """POST to the helper. Returns its parsed response, or raises."""
    body = json.dumps({
        "mac": mac,
        "broadcasts": list(broadcasts),
        "ports": list(ports),
    }).encode()

    conn = _UnixHTTPConnection(HELPER_SOCKET_PATH)
    try:
        conn.request("POST", "/wake", body=body, headers={
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        })
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise RuntimeError(f"helper returned {resp.status}: {data!r}")
        return json.loads(data)
    finally:
        conn.close()


# -- public API ----------------------------------------------------
def wake_and_wait_stream(
    mac: str,
    target_url: str,
    broadcasts: list,
    max_wait_s: int,
    poll_interval_s: float,
    ports: tuple = (9, 7),
):
    """
    Generator yielding (status_string, WakeResult_or_None) tuples.
    Status string is None on the final tuple; WakeResult is None on
    intermediate tuples.
    """
    start = time.monotonic()

    yield ("⏳ *Node Gamma is asleep — sending wake packet via host helper...*\n\n", None)

    try:
        result = _call_helper(mac, broadcasts, ports)
    except FileNotFoundError:
        msg = (
            "WoL helper socket not found at /run/jarvis-wol/wol.sock. "
            "Is jarvis-wol.socket enabled on the host?"
        )
        logger.error(msg)
        yield (
            f"⚠️ *{msg} Falling back to CPU model.*\n\n",
            WakeResult(sent=False, awoke=False, elapsed_seconds=0.0, packets_sent=0, error=msg),
        )
        return
    except Exception as e:
        logger.error("WoL helper call failed: %s", e)
        yield (
            f"⚠️ *Wake-on-LAN failed: {e}. Falling back to CPU model.*\n\n",
            WakeResult(sent=False, awoke=False, elapsed_seconds=0.0, packets_sent=0, error=str(e)),
        )
        return

    sent_count = int(result.get("sent", 0))
    if sent_count == 0:
        errors = result.get("errors", [])
        msg = "; ".join(errors) if errors else "no packets sent"
        yield (
            f"⚠️ *Helper reported no packets sent ({msg}). Falling back to CPU model.*\n\n",
            WakeResult(sent=False, awoke=False, elapsed_seconds=0.0, packets_sent=0, error=msg),
        )
        return

    yield (f"📡 *{sent_count} wake packets sent. Waiting for Gamma to respond...*\n\n", None)

    deadline = start + max_wait_s
    last_status_emit = 0.0
    STATUS_EMIT_EVERY = 10.0

    while time.monotonic() < deadline:
        time.sleep(poll_interval_s)
        elapsed = time.monotonic() - start

        try:
            r = requests.get(target_url, timeout=2.0)
            if r.status_code == 200:
                yield (
                    f"✅ *Gamma online after {elapsed:.0f}s.*\n\n",
                    WakeResult(sent=True, awoke=True, elapsed_seconds=elapsed, packets_sent=sent_count),
                )
                return
        except requests.RequestException:
            pass

        if elapsed - last_status_emit >= STATUS_EMIT_EVERY:
            yield (f"⏳ *Still waiting for Gamma... ({elapsed:.0f}s / {max_wait_s}s)*\n\n", None)
            last_status_emit = elapsed

    elapsed = time.monotonic() - start
    yield (
        f"⚠️ *Gamma did not respond within {max_wait_s}s. Falling back to CPU model.*\n\n",
        WakeResult(sent=True, awoke=False, elapsed_seconds=elapsed, packets_sent=sent_count, error="timeout"),
    )
