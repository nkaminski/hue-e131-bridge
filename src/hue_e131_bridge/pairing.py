"""Metadata directory configuration and Philips Hue Bridge pairing utilities."""

import contextlib
import logging
import os
import sys
import time

import requests
import urllib3
from hue_entertainment_pykit import Bridge, Entertainment
from hue_entertainment_pykit.bridge.bridge_repository import BridgeRepository
from hue_entertainment_pykit.utils.file_handler import FileHandler

logger = logging.getLogger(__name__)

DATA_DIR_ENV_VAR = "HUE_E131_DATA_DIR"
DEFAULT_PAIR_TIMEOUT = 60.0
HTTP_REQUEST_TIMEOUT = 4.0
AUTH_POLL_INTERVAL = 1.5
HUE_DEVICE_TYPE = "hue_e131_bridge#app"


def resolve_data_dir(data_dir: str | None = None) -> str:
    """Resolve the absolute path to the bridge data directory."""
    raw_dir = data_dir or os.environ.get(DATA_DIR_ENV_VAR) or os.path.join(os.getcwd(), "data")
    return os.path.abspath(os.path.expanduser(raw_dir))


def configure_data_dir(data_dir: str | None = None) -> str:
    """Configure the directory for bridge auth and metadata JSON files."""
    resolved_dir = resolve_data_dir(data_dir)
    FileHandler.AUTH_FILE_PATH = os.path.join(resolved_dir, "auth.json")
    FileHandler.BRIDGE_FILE_PATH = os.path.join(resolved_dir, "bridge.json")
    return resolved_dir


def _load_saved_bridge_ip() -> str | None:
    """Return the previously saved Hue Bridge IP from bridge.json, if present."""
    with contextlib.suppress(FileNotFoundError, ValueError):
        saved = FileHandler.read_json(FileHandler.BRIDGE_FILE_PATH)
        if saved and "internalipaddress" in saved:
            return str(saved["internalipaddress"])
    return None


def _poll_for_auth(target_ip: str, timeout: float) -> dict[str, str] | None:
    """Poll the Hue Bridge until the link button is pressed or timeout expires."""
    start_time = time.monotonic()
    while time.monotonic() - start_time < timeout:
        remaining = int(timeout - (time.monotonic() - start_time))
        with contextlib.suppress(requests.RequestException):
            resp = requests.post(
                f"https://{target_ip}/api",
                json={"devicetype": HUE_DEVICE_TYPE, "generateclientkey": True},
                verify=False,
                timeout=HTTP_REQUEST_TIMEOUT,
            )
            data = resp.json()
            if isinstance(data, list) and data and (success := data[0].get("success")):
                print()
                return {
                    "username": success["username"],
                    "clientkey": success["clientkey"],
                }
        print(f"\rWaiting for button press... ({remaining:2d}s remaining)", end="", flush=True)
        time.sleep(AUTH_POLL_INTERVAL)
    print()
    return None


def _save_and_display_bridge_metadata(target_ip: str) -> None:
    """Fetch bridge metadata and print configured entertainment areas."""
    try:
        bridge_data = BridgeRepository().fetch_bridge_data(target_ip)
        FileHandler.write_json(FileHandler.BRIDGE_FILE_PATH, bridge_data)
        bridge = Bridge.from_dict(bridge_data)
        configs = Entertainment(bridge).get_entertainment_configs()
        print(f"Saved configuration for '{bridge.get_name()}' to {FileHandler.BRIDGE_FILE_PATH}.")
        if not configs:
            return
        print(f"\nDiscovered {len(configs)} Entertainment Area(s):")
        for cfg in configs.values():
            print(f"  - '{cfg.name or 'Unnamed'}' ({cfg.id}) - {len(cfg.channels)} channels")
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.warning("Could not immediately fetch entertainment configurations: %s", exc)


def pair_bridge(
    bridge_ip: str | None = None,
    timeout: float = DEFAULT_PAIR_TIMEOUT,
    data_dir: str | None = None,
) -> None:
    """Pair with a Philips Hue Bridge by waiting for the link button press."""
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    configure_data_dir(data_dir)

    target_ip = bridge_ip or _load_saved_bridge_ip()
    if not target_ip:
        sys.exit("Error: Specify --bridge-ip <ip> (or set bridge_ip in config.yaml).")

    print(f"Targeting Hue Bridge at {target_ip}")
    print("Please press the Link button on top of your Philips Hue Bridge...")

    paired_auth = _poll_for_auth(target_ip, timeout)
    if not paired_auth:
        sys.exit(
            f"Error: Timed out waiting for Link button press ({int(timeout)}s). "
            "Please run again and press the button on the bridge."
        )

    auth_path = FileHandler.AUTH_FILE_PATH
    os.makedirs(os.path.dirname(auth_path), exist_ok=True)
    FileHandler.write_json(auth_path, paired_auth)
    print(f"Success! Linked with Hue Bridge at {target_ip}.")
    _save_and_display_bridge_metadata(target_ip)
