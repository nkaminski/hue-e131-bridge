"""Unit tests for hue_e131_bridge."""

import os
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from hue_entertainment_pykit.utils.file_handler import FileHandler

from hue_e131_bridge import (
    AUTO_CONTROL_CHANNEL,
    BridgeConfig,
    DATA_DIR_ENV_VAR,
    DDPReceiver,
    DEFAULT_CONTROL_CHANNEL,
    E131HueBridge,
    TestChaseReceiver,
    configure_data_dir,
    pair_bridge,
)
from hue_e131_bridge.bridge import DMX_UNIVERSE_SIZE
from hue_e131_bridge.cli import parse_args
from hue_e131_bridge.protocols import DDP_FLAG_PUSH, DDP_FLAG_QUERY, DDP_FLAG_TIMECODE


class TestE131HueBridge(unittest.TestCase):
    """Test DMX mapping, desk switch, deduplication, and pairing."""

    def setUp(self) -> None:
        orig_auth = FileHandler.AUTH_FILE_PATH
        orig_bridge = FileHandler.BRIDGE_FILE_PATH
        self.addCleanup(self._restore_file_paths, orig_auth, orig_bridge)

        self.mock_streaming = MagicMock()
        self.mock_config = MagicMock()
        self.mock_config.id = "area-1"
        self.mock_config.name = "Studio"
        self.mock_config.channels = [
            MagicMock(channel_id=1, position=None),
            MagicMock(channel_id=0, position=None),
        ]
        self.bridge = E131HueBridge(
            self.mock_streaming, self.mock_config, BridgeConfig(fps=50.0)
        )

    @staticmethod
    def _restore_file_paths(auth_path: str, bridge_path: str) -> None:
        FileHandler.AUTH_FILE_PATH = auth_path
        FileHandler.BRIDGE_FILE_PATH = bridge_path

    def test_default_control_channel_is_512(self) -> None:
        """Test that the desk enable switch defaults to channel 512."""
        self.assertEqual(self.bridge.settings.control_channel, DMX_UNIVERSE_SIZE)
        self.assertEqual(DEFAULT_CONTROL_CHANNEL, DMX_UNIVERSE_SIZE)

    def test_desk_switch_disabled_ignores_stream(self) -> None:
        """Test that channel 512 = 0 keeps the Hue stream inactive."""
        dmx_off = [0] * DMX_UNIVERSE_SIZE
        dmx_off[0:6] = [255, 0, 0, 0, 255, 0]
        self.bridge.handle_dmx_data(dmx_off)
        self.mock_streaming.start_stream.assert_not_called()
        self.assertFalse(self.bridge.is_stream_active)

    def test_desk_switch_enables_and_releases_streaming(self) -> None:
        """Test that channel 512 >= 128 starts streaming and < 128 releases it."""
        dmx = [0] * DMX_UNIVERSE_SIZE
        dmx[0:6] = [255, 0, 0, 0, 255, 0]
        dmx[511] = 255

        self.bridge.handle_dmx_data(dmx)
        self.mock_streaming.start_stream.assert_called_once()
        self.mock_streaming.set_color_space.assert_called_once_with("rgb")
        self.assertTrue(self.bridge.is_stream_active)
        self.mock_streaming.set_input.assert_called_once_with(
            {0: (255, 0, 0), 1: (0, 255, 0)}
        )

        dmx[511] = 0
        self.bridge.handle_dmx_data(dmx)
        self.mock_streaming.stop_stream.assert_called_once()
        self.assertFalse(self.bridge.is_stream_active)

    def test_deduplication_skips_unchanged_fixture_colors(self) -> None:
        """Test that identical successive frames are not re-sent within keepalive."""
        dmx = [0] * DMX_UNIVERSE_SIZE
        dmx[0:6] = [100, 150, 200, 10, 20, 30]
        dmx[511] = 255

        self.bridge.handle_dmx_data(dmx)
        self.bridge.handle_dmx_data(dmx)
        self.assertEqual(self.mock_streaming.set_input.call_count, 1)

        self.bridge._last_send_time = 0.0  # pylint: disable=protected-access
        dmx[3:6] = [11, 22, 33]
        self.bridge.handle_dmx_data(dmx)
        self.assertEqual(self.mock_streaming.set_input.call_count, 2)

    def test_rate_limited_frame_does_not_swallow_color_change(self) -> None:
        """Test that a color change arriving within min_interval is sent on the next frame."""
        dmx = [0] * DMX_UNIVERSE_SIZE
        dmx[0:3] = [255, 255, 255]
        dmx[511] = 255
        self.bridge.handle_dmx_data(dmx)
        self.assertEqual(self.mock_streaming.set_input.call_count, 1)

        dmx[0:3] = [0, 0, 0]
        self.bridge.handle_dmx_data(dmx)
        self.assertEqual(self.mock_streaming.set_input.call_count, 1)

        self.bridge._last_send_time = 0.0  # pylint: disable=protected-access
        self.bridge.handle_dmx_data(dmx)
        self.assertEqual(self.mock_streaming.set_input.call_count, 2)

    def test_inactivity_watchdog_releases_stream(self) -> None:
        """Test that stopping the Hue stream marks it inactive."""
        self.bridge.handle_dmx_data([0] * 511 + [255])
        self.assertTrue(self.bridge.is_stream_active)

        self.bridge._last_activity_time = time.monotonic() - 0.5  # pylint: disable=protected-access
        self.bridge._stop_hue_stream()  # pylint: disable=protected-access
        self.assertFalse(self.bridge.is_stream_active)

    def test_auto_control_channel_activates_on_nonzero_and_blackouts_on_zero(self) -> None:
        """Test that control_channel=-1 enables on non-zero and releases after all-zero timeout."""
        bridge = E131HueBridge(
            self.mock_streaming,
            self.mock_config,
            BridgeConfig(control_channel=AUTO_CONTROL_CHANNEL, fps=50.0, timeout=0.05),
        )
        zeros = [0] * 6
        bridge.handle_dmx_data(zeros)
        self.mock_streaming.start_stream.assert_not_called()
        self.assertFalse(bridge.is_stream_active)

        bridge.handle_dmx_data([0, 0, 0, 10, 0, 0])
        self.mock_streaming.start_stream.assert_called_once()
        self.assertTrue(bridge.is_stream_active)
        # pylint: disable=protected-access
        active_ts = bridge._last_activity_time
        bridge._last_send_time = 0.0

        bridge.handle_dmx_data(zeros)
        self.assertEqual(bridge._last_activity_time, active_ts)
        self.mock_streaming.set_input.assert_called_with({0: (0, 0, 0), 1: (0, 0, 0)})

        bridge._receiver = MagicMock()
        bridge._last_activity_time = time.monotonic() - 1.0
        bridge.start()
        time.sleep(0.3)
        bridge.stop()
        self.mock_streaming.stop_stream.assert_called_once()
        self.assertFalse(bridge.is_stream_active)

    def test_configure_data_dir_env_and_override(self) -> None:
        """Test HUE_E131_DATA_DIR environment variable and explicit override."""
        with patch.dict(os.environ, {DATA_DIR_ENV_VAR: "/tmp/hue_env_meta"}):
            expected_env = os.path.abspath("/tmp/hue_env_meta")
            self.assertEqual(configure_data_dir(), expected_env)
            self.assertEqual(FileHandler.AUTH_FILE_PATH, os.path.join(expected_env, "auth.json"))
            self.assertEqual(
                FileHandler.BRIDGE_FILE_PATH, os.path.join(expected_env, "bridge.json")
            )
            self.assertEqual(
                configure_data_dir("/tmp/hue_cli_meta"),
                os.path.abspath("/tmp/hue_cli_meta"),
            )

    def test_parse_args_pair_flag_and_subcommand(self) -> None:
        """Test that both --pair and 'pair' subcommand set pair=True."""
        args_flag, cfg_flag = parse_args(
            ["--pair", "--bridge-ip", "1.2.3.4", "--data-dir", "/tmp/d"]
        )
        self.assertTrue(args_flag.pair)
        self.assertEqual(cfg_flag.bridge_ip, "1.2.3.4")
        self.assertEqual(args_flag.data_dir, "/tmp/d")

        args_sub, cfg_sub = parse_args(["pair", "--bridge-ip", "1.2.3.4"])
        self.assertTrue(args_sub.pair)
        self.assertEqual(cfg_sub.bridge_ip, "1.2.3.4")

        _, cfg_test = parse_args(["--protocol", "test"])
        self.assertEqual(cfg_test.protocol, "test")

    def test_parse_args_loads_yaml_config_and_cli_overrides(self) -> None:
        """Test that config.yaml in data_dir sets defaults and CLI flags override them."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            with open(os.path.join(tmp_dir, "config.yaml"), "w", encoding="utf-8") as handle:
                handle.write(
                    "area-name: Media Room\n"
                    "protocol: ddp\n"
                    "universe: 3\n"
                    "start_channel: 10\n"
                    "control_channel: 0\n"
                    "fps: 20.0\n"
                )
            _, settings = parse_args(["--data-dir", tmp_dir, "--protocol", "e131"])
            self.assertEqual(settings.area_name, "Media Room")
            self.assertEqual(settings.protocol, "e131")
            self.assertEqual(settings.universe, 3)
            self.assertEqual(settings.start_channel, 10)
            self.assertIsNone(settings.control_channel)
            self.assertEqual(settings.fps, 20.0)

    def test_parse_args_rejects_unknown_yaml_key(self) -> None:
        """Test that unknown keys in config.yaml raise ValueError."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            with open(os.path.join(tmp_dir, "config.yaml"), "w", encoding="utf-8") as handle:
                handle.write("unknown_option: 123\n")
            with self.assertRaises(ValueError):
                parse_args(["--data-dir", tmp_dir])

    @staticmethod
    def _ddp_packet(
        flags: int, offset: int, payload: bytes, *, dest_id: int = 1, extra: bytes = b""
    ) -> bytes:
        """Build a raw DDP datagram for unit tests."""
        return struct.pack(">BBBBIH", flags, 1, 1, dest_id, offset, len(payload)) + extra + payload

    def test_ddp_receiver_assembles_packets_and_dispatches_on_push(self) -> None:
        """Test that DDPReceiver buffers fragments and invokes callback on PUSH."""
        frames: list[bytes] = []
        receiver = DDPReceiver(frames.append)

        pkt1 = self._ddp_packet(0x40, 0, bytes([255, 10, 20]))
        pkt2 = self._ddp_packet(
            0x40 | DDP_FLAG_PUSH | DDP_FLAG_TIMECODE,
            3,
            bytes([30, 40, 50]),
            extra=b"\x00\x00\x00\x00",
        )
        query_pkt = self._ddp_packet(0x40 | DDP_FLAG_QUERY, 0, b"", dest_id=250)

        self.assertFalse(receiver.process_packet(pkt1))
        self.assertFalse(receiver.process_packet(query_pkt))
        self.assertTrue(receiver.process_packet(pkt2))
        self.assertEqual(frames, [bytes([255, 10, 20, 30, 40, 50])])

    def test_ddp_bridge_maps_frames_without_control_channel(self) -> None:
        """Test that E131HueBridge in DDP mode maps incoming DDP payloads to Hue."""
        bridge = E131HueBridge(
            self.mock_streaming,
            self.mock_config,
            BridgeConfig(protocol="ddp", control_channel=None, fps=50.0),
        )
        pkt = self._ddp_packet(0x40 | DDP_FLAG_PUSH, 0, bytes([10, 20, 30, 40, 50, 60]))
        DDPReceiver(bridge.handle_dmx_data).process_packet(pkt)
        self.mock_streaming.start_stream.assert_called_once()
        self.mock_streaming.set_input.assert_called_once_with(
            {0: (10, 20, 30), 1: (40, 50, 60)}
        )

    def test_chase_protocol_cycles_channels_and_stops(self) -> None:
        """Test that TestChaseReceiver steps through channels in order and stops cleanly."""
        done = threading.Event()
        frames: list[dict[int, tuple[int, int, int]]] = []
        bridge = E131HueBridge(
            self.mock_streaming, self.mock_config, BridgeConfig(protocol="test", fps=50.0)
        )

        def record_frame(batch: dict[int, tuple[int, int, int]]) -> None:
            frames.append(dict(batch))
            bridge._last_send_time = 0.0  # pylint: disable=protected-access
            if len(frames) >= 3:
                done.set()

        self.mock_streaming.set_input.side_effect = record_frame
        chase = TestChaseReceiver(
            bridge.handle_dmx_data,
            fixture_count=2,
            control_channel=DEFAULT_CONTROL_CHANNEL,
            interval=0.0,
        )
        chase.start()
        self.assertTrue(done.wait(timeout=2.0))
        chase.stop()
        bridge.stop()

        self.mock_streaming.start_stream.assert_called_once()
        self.mock_streaming.stop_stream.assert_called_once()
        self.assertEqual(
            frames[:3],
            [
                {0: (255, 255, 255), 1: (0, 0, 0)},
                {0: (0, 0, 0), 1: (255, 255, 255)},
                {0: (255, 255, 255), 1: (0, 0, 0)},
            ],
        )

    def test_channels_sorted_left_to_right_by_x_position(self) -> None:
        """Test that fixtures are ordered left-to-right along the X axis."""
        self.mock_config.channels = [
            MagicMock(channel_id=0, position=MagicMock(x=1.0, y=1.0, z=1.0)),
            MagicMock(channel_id=1, position=MagicMock(x=-1.0, y=1.0, z=1.0)),
            MagicMock(channel_id=2, position=MagicMock(x=0.0, y=1.0, z=1.0)),
        ]
        bridge = E131HueBridge(self.mock_streaming, self.mock_config)
        # pylint: disable=protected-access
        self.assertEqual([ch_id for *_, ch_id in bridge._fixtures], [1, 2, 0])

    @patch("hue_e131_bridge.pairing.Entertainment")
    @patch("hue_e131_bridge.pairing.BridgeRepository")
    @patch("hue_e131_bridge.pairing.FileHandler")
    @patch("hue_e131_bridge.pairing.requests.post")
    def test_pair_bridge_success(self, mock_post, mock_fh, mock_repo_cls, _mock_ent) -> None:
        """Test that pair_bridge polls bridge, saves auth, and fetches metadata."""
        mock_fh.AUTH_FILE_PATH = "/tmp/test_hue_data/auth.json"
        mock_fh.BRIDGE_FILE_PATH = "/tmp/test_hue_data/bridge.json"
        mock_post.return_value.json.return_value = [
            {"success": {"username": "test_user", "clientkey": "test_key"}}
        ]
        mock_repo_cls.return_value.fetch_bridge_data.return_value = {
            "id": "b1",
            "rid": "r1",
            "internalipaddress": "192.0.2.10",
            "swversion": 1234,
            "username": "test_user",
            "hue-application-id": "app1",
            "clientkey": "test_key",
            "name": "Test Bridge",
        }

        pair_bridge("192.0.2.10", timeout=5.0)
        mock_fh.write_json.assert_any_call(
            mock_fh.AUTH_FILE_PATH,
            {"username": "test_user", "clientkey": "test_key"},
        )
        mock_repo_cls.return_value.fetch_bridge_data.assert_called_once_with("192.0.2.10")


if __name__ == "__main__":
    unittest.main()
