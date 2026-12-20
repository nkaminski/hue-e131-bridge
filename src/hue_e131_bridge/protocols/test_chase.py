"""Built-in channel chase test protocol generator."""

import itertools
import logging

from .base import FrameCallback, ProtocolReceiver

logger = logging.getLogger(__name__)

DEFAULT_CHASE_INTERVAL = 0.5
CHASE_ON_BYTES = b"\xff\xff\xff"
CONTROL_ENABLED_VALUE = 255


class TestChaseReceiver(ProtocolReceiver):
    """Generate continuous left-to-right RGB chase frames on a dedicated thread."""

    # pylint: disable=too-many-arguments,too-many-positional-arguments
    def __init__(
        self,
        callback: FrameCallback,
        fixture_count: int,
        start_channel: int = 1,
        control_channel: int | None = None,
        interval: float = DEFAULT_CHASE_INTERVAL,
    ) -> None:
        super().__init__(callback)
        self.fixture_count = fixture_count
        self.start_channel = start_channel
        self.control_channel = control_channel
        self.interval = interval
        self._frame_size = max((start_channel - 1) + fixture_count * 3, control_channel or 0)

    def describe(self) -> str:
        """Return a formatted status line for the patch table."""
        return f"Test Chase Mode    : {self.interval:.2f}s per fixture"

    def start(self) -> None:
        """Start the chase generator thread."""
        if self.fixture_count <= 0:
            return
        self._start_thread("test-chase-receiver", self._chase_loop)
        logger.info("Running continuous channel chase test (Ctrl+C to stop)")

    def stop(self) -> None:
        """Stop the chase generator thread."""
        self._stop_thread()

    def build_frame(self, active_index: int) -> bytes:
        """Build a channel frame with a single RGB fixture lit white."""
        frame = bytearray(self._frame_size)
        if self.control_channel is not None:
            frame[self.control_channel - 1] = CONTROL_ENABLED_VALUE
        base = (self.start_channel - 1) + active_index * 3
        frame[base:base + 3] = CHASE_ON_BYTES
        return bytes(frame)

    def _chase_loop(self) -> None:
        """Step through each fixture continuously until stopped."""
        for idx in itertools.cycle(range(self.fixture_count)):
            if self._stop_event.is_set():
                break
            self._dispatch(self.build_frame(idx))
            if self._stop_event.wait(self.interval):
                break
