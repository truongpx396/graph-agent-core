"""Ending the streams that never end on their own when the API is told to stop (specs/035).

uvicorn, told to stop, closes its listener and then waits for every open connection to finish before it runs the app's own shutdown (checked in 0.52.4: no timeout unless
`timeout_graceful_shutdown` is set). A chat turn is bounded; a hint stream is open as long as a page is, so without this every deploy would wait out the container's whole
grace period (60 s in production) and then be killed. The lifespan's shutdown comes too late to help, so the process's own SIGTERM and SIGINT handlers (uvicorn's, installed
before the lifespan starts) are chained: the stream is told first, then uvicorn does what it always did.
"""
import asyncio
import contextlib
import logging
import signal
from collections.abc import Callable
from types import FrameType

logger = logging.getLogger(__name__)

_SIGNALS = (signal.SIGTERM, signal.SIGINT)


class Drain:
    def __init__(self) -> None:
        self._event = asyncio.Event()

    @property
    def draining(self) -> bool:
        return self._event.is_set()

    def begin(self) -> None:
        self._event.set()

    async def wait(self) -> None:
        await self._event.wait()

    def install(self, loop: asyncio.AbstractEventLoop) -> None:
        """Chains the stop signals. Only the main thread may install a handler (a server started in another thread, or a test, is left as it was)."""
        for number in _SIGNALS:
            previous = signal.getsignal(number)
            with contextlib.suppress(ValueError):  # not the main thread
                signal.signal(number, self._chained(loop, previous))

    def _chained(
        self, loop: asyncio.AbstractEventLoop, previous: Callable[[int, FrameType | None], object] | int | signal.Handlers | None
    ) -> Callable[[int, FrameType | None], None]:
        def handler(number: int, frame: FrameType | None) -> None:
            loop.call_soon_threadsafe(self.begin)  # a signal handler runs between two bytecodes of the main thread: the loop is told, not called
            if callable(previous):
                previous(number, frame)

        return handler


drain = Drain()
