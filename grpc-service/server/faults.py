"""
The chaos benchmark's gRPC fault (stage 3 phase 3c; chaos/__init__.py lists them all): with LAB_FAULT=grpc-slow:<ms>
the server waits that long on every call, as a slow service would. Off unless LAB_FAULT names it; other faults
and unknown text change nothing.
"""

import os
import time

import grpc


def delay_ms(environ=os.environ):
    text = (environ.get("LAB_FAULT") or "").strip()
    if not text.startswith("grpc-slow:"):
        return 0.0
    try:
        ms = float(text.split(":", 1)[1])
    except ValueError:
        return 0.0
    return ms if 0 < ms <= 60_000 else 0.0


class SlowInterceptor(grpc.ServerInterceptor):
    """Waits delay_ms before every call."""

    def __init__(self, ms):
        self.seconds = ms / 1000

    def intercept_service(self, continuation, handler_call_details):
        time.sleep(self.seconds)
        return continuation(handler_call_details)
