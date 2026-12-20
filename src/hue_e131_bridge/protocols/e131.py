"""ANSI E1.31 (sACN) protocol receiver."""

import contextlib
import logging

import sacn

from .base import FrameCallback, ProtocolReceiver

logger = logging.getLogger(__name__)


class E131Receiver(ProtocolReceiver):
    """Receive E1.31 (sACN) DMX frames on a dedicated sACN receiver thread."""

    def __init__(self, callback: FrameCallback, universe: int = 1) -> None:
        super().__init__(callback)
        self.universe = universe
        self._receiver: sacn.sACNreceiver | None = None

    def describe(self) -> str:
        """Return a formatted status line for the patch table."""
        return f"E1.31 Universe     : {self.universe}"

    def start(self) -> None:
        """Start the sACN receiver thread and join the universe multicast group."""
        if self._receiver is not None:
            return
        receiver = sacn.sACNreceiver()
        receiver.start()
        receiver.join_multicast(self.universe)
        receiver.register_listener(
            "universe",
            lambda packet: self._dispatch(packet.dmxData),
            universe=self.universe,
        )
        self._receiver = receiver
        logger.info("Listening for E1.31 on Universe %d", self.universe)

    def stop(self) -> None:
        """Leave multicast and stop the sACN receiver thread."""
        if self._receiver is None:
            return
        with contextlib.suppress(OSError):
            self._receiver.leave_multicast(self.universe)
            self._receiver.stop()
        self._receiver = None
