"""The limit on downloads at once: ``max_concurrent_files``.

The service runs each download in a task of its own. Before the task fetches a
byte, it takes one of :class:`DownloadSlots`' slots, and it holds it until the
download ends, however it ends. With every slot taken, a download waits for one
in the order it came, recorded pending (added, retried or resumed, #140) until
the downloader starts it, and the first to wait is the first to run.

- The limit is read each time a slot is given, so a SET_CONFIG that raises it
  starts the downloads that wait at once (:meth:`DownloadSlots.wake`); one that
  lowers it stops none: the running ones end first.
- A task cancelled while it waits (a pause, a cancel, a delete) leaves the line
  and takes no slot.
- :meth:`DownloadSlots.close`, as the service stops, ends every wait at once: no
  download starts while a stop waits, and those that waited are stopped, as the
  stop leaves the downloads it stops (paused).
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable


class DownloadSlots:
    """At most ``limit()`` downloads at once; the others wait their turn.

    ``async with slots:`` takes a slot, waiting for one when all are taken, and
    gives it back on the way out.
    """

    def __init__(self, limit: Callable[[], int]) -> None:
        self._limit = limit
        self._waiting: deque[asyncio.Future[None]] = deque()
        self._closed = False
        # The slots taken: those given to a task, including one a task woken
        # for it has not yet taken up.
        self.taken = 0

    async def __aenter__(self) -> DownloadSlots:
        if self._closed:
            raise asyncio.CancelledError
        future = asyncio.get_running_loop().create_future()
        self._waiting.append(future)
        self.wake()
        try:
            await future
        except asyncio.CancelledError:
            if future.done() and not future.cancelled():
                # The slot was given as the task was cancelled: give it on.
                self._release()
            else:
                future.cancel()
                self.wake()
            raise
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        self._release()

    def _release(self) -> None:
        self.taken -= 1
        self.wake()

    def wake(self) -> None:
        """Give the free slots to the tasks that wait, first come first."""
        while self._waiting and self.taken < self._limit():
            future = self._waiting.popleft()
            if not future.done():
                self.taken += 1
                future.set_result(None)

    def close(self) -> None:
        """End every wait, now and to come, as cancelled: the service stops."""
        self._closed = True
        while self._waiting:
            self._waiting.popleft().cancel()
