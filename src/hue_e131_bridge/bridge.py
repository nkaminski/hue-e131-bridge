"""ANSI E1.31 (sACN) and DDP to Philips Hue Entertainment bridge."""

from collections.abc import Sequence
from dataclasses import dataclass
import logging
import threading
import time
from typing import NamedTuple

from hue_entertainment_pykit import EntertainmentConfiguration, RGBColor, Streaming

from .protocols import (
    DDPReceiver,
    DEFAULT_DDP_PORT,
    E131Receiver,
    MAX_DDP_CHANNELS,
    ProtocolReceiver,
    TestChaseReceiver,
)

logger = logging.getLogger(__name__)

DMX_UNIVERSE_SIZE = 512
AUTO_CONTROL_CHANNEL = -1
DEFAULT_CONTROL_CHANNEL = DMX_UNIVERSE_SIZE
DEFAULT_CONTROL_THRESHOLD = 128
DEFAULT_FPS = 25.0
DEFAULT_INACTIVITY_TIMEOUT = 2.0
DEFAULT_PROTOCOL = "e131"
VALID_PROTOCOLS = ("e131", "ddp", "test")
COLOR_SPACE = "rgb"
MIN_RATE_HZ = 1.0
MAX_RATE_HZ = 36.0
KEEPALIVE_INTERVAL = 1.0
WATCHDOG_POLL_INTERVAL = 0.25
THREAD_JOIN_TIMEOUT = 2.0


class FixturePatch(NamedTuple):
    """Zero-based DMX RGB indices and Hue channel ID for one fixture."""

    r_idx: int
    g_idx: int
    b_idx: int
    channel_id: int


@dataclass(frozen=True)
class BridgeConfig:  # pylint: disable=too-many-instance-attributes
    """Validated runtime settings for E131HueBridge."""

    bridge_ip: str | None = None
    area_id: str | None = None
    area_name: str | None = None
    protocol: str = DEFAULT_PROTOCOL
    universe: int = 1
    ddp_port: int = DEFAULT_DDP_PORT
    start_channel: int = 1
    control_channel: int | None = DEFAULT_CONTROL_CHANNEL
    control_threshold: int = DEFAULT_CONTROL_THRESHOLD
    fps: float = DEFAULT_FPS
    timeout: float = DEFAULT_INACTIVITY_TIMEOUT

    def __post_init__(self) -> None:
        if self.protocol not in VALID_PROTOCOLS:
            raise ValueError(f"protocol must be one of {VALID_PROTOCOLS}")
        max_channel = MAX_DDP_CHANNELS if self.protocol == "ddp" else DMX_UNIVERSE_SIZE
        if not 1 <= self.start_channel <= max_channel:
            raise ValueError(f"start_channel must be between 1 and {max_channel}")
        if (
            self.control_channel is not None
            and self.control_channel != AUTO_CONTROL_CHANNEL
            and not 1 <= self.control_channel <= max_channel
        ):
            raise ValueError(
                f"control_channel must be {AUTO_CONTROL_CHANNEL}, 1..{max_channel}, or None"
            )


class E131HueBridge:
    """Expose a Philips Hue Entertainment Zone as 3-channel RGB fixtures."""

    # pylint: disable=too-many-instance-attributes
    def __init__(
        self,
        streaming: Streaming,
        entertainment_config: EntertainmentConfiguration,
        settings: BridgeConfig | None = None,
    ) -> None:
        self.streaming = streaming
        self.config = entertainment_config
        self.settings = settings or BridgeConfig()
        self.min_interval = 1.0 / max(MIN_RATE_HZ, min(self.settings.fps, MAX_RATE_HZ))

        # Precompute static DMX channel offsets ordered left-to-right by X position
        channels = sorted(self.config.channels, key=self._channel_sort_key)
        self._fixtures: tuple[FixturePatch, ...] = tuple(
            FixturePatch(
                r_idx=(base := (self.settings.start_channel - 1) + idx * 3),
                g_idx=base + 1,
                b_idx=base + 2,
                channel_id=ch.channel_id,
            )
            for idx, ch in enumerate(channels)
        )

        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._receiver: ProtocolReceiver = self._build_receiver()
        self._watchdog_thread: threading.Thread | None = None
        self._stream_active = False
        self._last_activity_time = 0.0
        self._last_send_time = 0.0
        self._last_colors: dict[int, RGBColor] = {}

    def _build_receiver(self) -> ProtocolReceiver:
        """Instantiate the protocol receiver for the configured input mode."""
        if self.settings.protocol == "ddp":
            return DDPReceiver(self.handle_dmx_data, port=self.settings.ddp_port)
        if self.settings.protocol == "test":
            ctrl = self.settings.control_channel
            return TestChaseReceiver(
                self.handle_dmx_data,
                fixture_count=len(self._fixtures),
                start_channel=self.settings.start_channel,
                control_channel=ctrl if ctrl is not None and ctrl > 0 else None,
            )
        return E131Receiver(self.handle_dmx_data, universe=self.settings.universe)

    @staticmethod
    def _channel_sort_key(channel: object) -> tuple[float, float, float, int]:
        """Return a left-to-right (X, Y, Z, channel_id) sort key for a Hue channel."""
        pos = getattr(channel, "position", None)
        coords = tuple(
            float(val) if isinstance(val := getattr(pos, axis, None), (int, float)) else 0.0
            for axis in ("x", "y", "z")
        )
        return (*coords, int(getattr(channel, "channel_id", 0)))

    @property
    def is_stream_active(self) -> bool:
        """Return True if the Hue Entertainment stream is currently active."""
        return self._stream_active

    def format_patch_table(self) -> str:
        """Return a formatted summary of the DMX fixture patch and control channel."""
        ctrl = self.settings.control_channel
        thresh = self.settings.control_threshold
        if ctrl is None:
            ctrl_desc = "Disabled (Active whenever frames are received)"
        elif ctrl == AUTO_CONTROL_CHANNEL:
            ctrl_desc = (
                f"Auto (Active when any fixture channel > 0; "
                f"releases after {self.settings.timeout:.1f}s all-zero)"
            )
        else:
            ctrl_desc = f"DMX {ctrl} (>= {thresh}: Desk, < {thresh}: Household)"
        lines = [
            f"Entertainment Area : {self.config.name or self.config.id} ({self.config.id})",
            self._receiver.describe(),
            f"Desk Enable Switch : {ctrl_desc}",
            "Fixture Patch      :",
            *(
                f"  Fixture {idx + 1:2d} (Hue Ch {ch_id:2d}) -> "
                f"DMX {r_idx + 1:3d} (R), {g_idx + 1:3d} (G), {b_idx + 1:3d} (B)"
                for idx, (r_idx, g_idx, b_idx, ch_id) in enumerate(self._fixtures)
            ),
        ]
        return "\n".join(lines)

    def start(self) -> None:
        """Start the configured protocol receiver and inactivity watchdog."""
        self._stop_event.clear()
        self._receiver.start()
        self._watchdog_thread = threading.Thread(
            target=self._watchdog_loop, name="e131-hue-watchdog", daemon=True
        )
        self._watchdog_thread.start()

    def stop(self) -> None:
        """Stop the protocol receiver and release the Hue Entertainment stream."""
        self._stop_event.set()
        self._receiver.stop()
        if self._watchdog_thread and self._watchdog_thread.is_alive():
            self._watchdog_thread.join(timeout=THREAD_JOIN_TIMEOUT)
        self._stop_hue_stream()

    def handle_dmx_data(self, dmx_data: Sequence[int]) -> None:
        """Process an incoming channel frame and dispatch a Hue packet."""
        now = time.monotonic()
        with self._lock:
            if self.settings.control_channel == AUTO_CONTROL_CHANNEL:
                if self._has_nonzero_fixture(dmx_data):
                    self._last_activity_time = now
                elif not self._stream_active:
                    return
            else:
                self._last_activity_time = now
                if not self._is_desk_enabled(dmx_data):
                    self._stop_hue_stream()
                    return

            if not self._start_hue_stream():
                return

            elapsed = now - self._last_send_time
            if elapsed < self.min_interval:
                return

            has_changes = False
            for r_idx, g_idx, b_idx, channel_id in self._fixtures:
                if b_idx >= len(dmx_data):
                    break
                color = (int(dmx_data[r_idx]), int(dmx_data[g_idx]), int(dmx_data[b_idx]))
                if color != self._last_colors.get(channel_id):
                    self._last_colors[channel_id] = color
                    has_changes = True

            if not has_changes and elapsed < KEEPALIVE_INTERVAL:
                return

            self.streaming.set_input(self._last_colors)
            self._last_send_time = now

    def _has_nonzero_fixture(self, dmx_data: Sequence[int]) -> bool:
        """Return True if any mapped fixture RGB channel is non-zero."""
        return any(
            dmx_data[r_idx] or dmx_data[g_idx] or dmx_data[b_idx]
            for r_idx, g_idx, b_idx, _ in self._fixtures
            if b_idx < len(dmx_data)
        )

    def _is_desk_enabled(self, dmx_data: Sequence[int]) -> bool:
        """Return True if the desk-enable control channel meets the threshold."""
        if self.settings.control_channel is None:
            return True
        idx = self.settings.control_channel - 1
        return idx < len(dmx_data) and dmx_data[idx] >= self.settings.control_threshold

    def _start_hue_stream(self) -> bool:
        """Start the Hue Entertainment stream if not already active."""
        with self._lock:
            if self._stream_active:
                return True
            try:
                logger.info("Desk control enabled; starting Hue Entertainment stream")
                self.streaming.start_stream()
                self.streaming.set_color_space(COLOR_SPACE)
                self._last_colors.clear()
                self._stream_active = True
                return True
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.error("Failed to start Hue stream: %s", exc)
                return False

    def _stop_hue_stream(self) -> None:
        """Stop the Hue Entertainment stream and restore household control."""
        with self._lock:
            if not self._stream_active:
                return
            try:
                logger.info("Releasing Hue Entertainment stream to household control")
                self.streaming.stop_stream()
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.error("Error stopping Hue stream: %s", exc)
            finally:
                self._stream_active = False
                self._last_colors.clear()

    def _watchdog_loop(self) -> None:
        """Release the Hue stream when incoming frames stop arriving."""
        while not self._stop_event.wait(WATCHDOG_POLL_INTERVAL):
            with self._lock:
                if (
                    not self._stream_active
                    or time.monotonic() - self._last_activity_time <= self.settings.timeout
                ):
                    continue
                logger.warning(
                    "Signal timeout (> %.1fs); releasing Hue stream",
                    self.settings.timeout,
                )
                self._stop_hue_stream()
