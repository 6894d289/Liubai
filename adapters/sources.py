"""Media-free event boundary for active PC, virtual clock and future device adapters."""
from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

from coach.contracts import Observation, SENSORS


class Context(Protocol):
    session_id: str
    task_version: int
    now: float
    simulated: bool


@dataclass(frozen=True)
class Source:
    name: str
    simulated: bool

    def make(self, ctx: Context, kind, *, duration=0, quality="ok", signals=(),
             event_id=None, at=None):
        if kind not in SENSORS or self.simulated != ctx.simulated:
            raise ValueError("source or event not admissible")
        event = Observation(event_id or uuid4().hex, ctx.session_id, ctx.task_version,
                            ctx.now if at is None else at, self.name, kind, duration,
                            quality, tuple(signals))
        if not event.valid():
            raise ValueError("invalid sensor event")
        return event


REPLAY = Source("replay", True)
BOARD_SIM = Source("board_sim", True)
CAMERA = Source("camera", False)
WINDOWS = Source("windows", False)


class Board:
    """No socket, no pairing by default. Consume only already authenticated summaries."""
    def __init__(self):
        self.paired = False
        self.source = Source("board", False)

    def make(self, ctx: Context, kind, **kwargs):
        if not self.paired:
            raise PermissionError("未配对的板端不可注入事件")
        return self.source.make(ctx, kind, **kwargs)
