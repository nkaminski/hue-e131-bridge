"""Base class for input protocol receivers."""

from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
import threading

FrameCallback = Callable[[Sequence[int]], None]

THREAD_JOIN_TIMEOUT = 2.0


class ProtocolReceiver(ABC):
    """Abstract base class for input protocol receivers with a dedicated receive thread."""

    def __init__(self, callback: FrameCallback) -> None:
        self._callback = callback
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @abstractmethod
    def describe(self) -> str:
        """Return a formatted status line for the bridge patch table."""

    @abstractmethod
    def start(self) -> None:
        """Start receiving frames for this protocol."""

    @abstractmethod
    def stop(self) -> None:
        """Stop receiving frames and release protocol resources."""

    def _dispatch(self, frame: Sequence[int]) -> None:
        """Forward a received channel frame to the bridge callback."""
        self._callback(frame)

    def _start_thread(self, name: str, target: Callable[[], None]) -> None:
        """Start a daemon worker thread if not already running."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=target, name=name, daemon=True)
        self._thread.start()

    def _stop_thread(self) -> None:
        """Signal the worker thread to stop and wait for it to exit."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=THREAD_JOIN_TIMEOUT)
        self._thread = None
