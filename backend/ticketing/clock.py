from contextlib import contextmanager
from datetime import datetime, timezone
from threading import local

_state = local()


def server_now():
    frozen = getattr(_state, "frozen", None)
    if frozen is not None:
        return frozen
    return datetime.now(timezone.utc)


def set_server_clock(dt):
    if dt is None:
        _state.frozen = None
        return
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    _state.frozen = dt.astimezone(timezone.utc)


@contextmanager
def freeze_clock(dt):
    old = getattr(_state, "frozen", None)
    set_server_clock(dt)
    try:
        yield
    finally:
        set_server_clock(old)
