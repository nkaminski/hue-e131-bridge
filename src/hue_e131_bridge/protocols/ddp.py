"""Distributed Display Protocol (DDP) UDP receiver."""

import contextlib
import logging
import socket
import struct

from .base import FrameCallback, ProtocolReceiver

logger = logging.getLogger(__name__)

DEFAULT_DDP_PORT = 4048
DDP_HEADER_LEN = 10
DDP_TIMECODE_LEN = 4
DDP_HEADER_STRUCT = struct.Struct(">BBBBIH")
DDP_FLAG_PUSH = 0x01
DDP_FLAG_QUERY = 0x02
DDP_FLAG_REPLY = 0x04
DDP_FLAG_TIMECODE = 0x10
DDP_DATA_DEST_IDS = frozenset({0, 1, 255})
MAX_DDP_CHANNELS = 16384
DDP_RECV_BUFFER_SIZE = 2048
DDP_SOCKET_TIMEOUT = 0.5


class DDPReceiver(ProtocolReceiver):
    """Receive UDP DDP frames on a dedicated thread and assemble channel bytes."""

    def __init__(
        self,
        callback: FrameCallback,
        port: int = DEFAULT_DDP_PORT,
        bind_address: str = "0.0.0.0",
        max_channels: int = MAX_DDP_CHANNELS,
    ) -> None:
        super().__init__(callback)
        self._bind_addr = (bind_address, port)
        self.max_channels = max_channels
        self._socket: socket.socket | None = None
        self._frame_buffer = bytearray()

    @property
    def port(self) -> int:
        """Return the bound UDP port."""
        return self._bind_addr[1]

    def describe(self) -> str:
        """Return a formatted status line for the patch table."""
        return f"DDP UDP Port       : {self.port}"

    def start(self) -> None:
        """Bind the UDP socket and start the DDP receiver thread."""
        if self._socket is not None:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(DDP_SOCKET_TIMEOUT)
        sock.bind(self._bind_addr)
        self._socket = sock
        self._start_thread("ddp-receiver", self._receive_loop)
        logger.info("Listening for DDP on UDP %s:%d", *self._bind_addr)

    def stop(self) -> None:
        """Stop the DDP receiver thread and close the UDP socket."""
        self._stop_event.set()
        if self._socket is not None:
            with contextlib.suppress(OSError):
                self._socket.close()
            self._socket = None
        self._stop_thread()

    def process_packet(self, packet: bytes) -> bool:
        """Parse one DDP datagram into the frame buffer and dispatch on PUSH."""
        if len(packet) < DDP_HEADER_LEN:
            return False

        flags1, _seq, _data_type, dest_id, offset, data_len = DDP_HEADER_STRUCT.unpack_from(packet)
        if flags1 & (DDP_FLAG_QUERY | DDP_FLAG_REPLY) or dest_id not in DDP_DATA_DEST_IDS:
            return False

        header_len = DDP_HEADER_LEN + (DDP_TIMECODE_LEN if flags1 & DDP_FLAG_TIMECODE else 0)
        if len(packet) < header_len:
            return False

        payload = packet[header_len:header_len + data_len]
        if offset < self.max_channels and payload:
            end = min(offset + len(payload), self.max_channels)
            if end > len(self._frame_buffer):
                self._frame_buffer.extend(b"\x00" * (end - len(self._frame_buffer)))
            self._frame_buffer[offset:end] = payload[:end - offset]

        if not flags1 & DDP_FLAG_PUSH:
            return False

        self._dispatch(bytes(self._frame_buffer))
        return True

    def _receive_loop(self) -> None:
        """Receive UDP datagrams until stopped."""
        while not self._stop_event.is_set() and self._socket is not None:
            try:
                packet, _ = self._socket.recvfrom(DDP_RECV_BUFFER_SIZE)
            except TimeoutError:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                logger.exception("Error receiving DDP packet")
                continue
            self.process_packet(packet)
