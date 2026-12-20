"""Command-line interface and YAML config loader for hue-e131-bridge."""

import argparse
from dataclasses import fields
import logging
import os
import signal
import sys
import threading

import urllib3
import yaml
from hue_entertainment_pykit import (
    Bridge,
    Discovery,
    Entertainment,
    EntertainmentConfiguration,
    Streaming,
    setup_logs,
)

from .bridge import BridgeConfig, E131HueBridge, VALID_PROTOCOLS
from .pairing import (
    DATA_DIR_ENV_VAR,
    DEFAULT_PAIR_TIMEOUT,
    configure_data_dir,
    pair_bridge,
    resolve_data_dir,
)

CONFIG_FILENAMES = ("config.yaml", "config.yml")
_CONFIG_FIELDS = frozenset(field.name for field in fields(BridgeConfig))


def load_config(data_dir: str, **overrides: object) -> BridgeConfig:
    """Load BridgeConfig from optional config.yaml/config.yml with keyword overrides."""
    config_path = next(
        (p for name in CONFIG_FILENAMES if os.path.isfile(p := os.path.join(data_dir, name))),
        None,
    )
    values: dict[str, object] = {}
    if config_path is not None:
        with open(config_path, encoding="utf-8") as handle:
            raw = yaml.safe_load(handle)
        if raw is not None:
            if not isinstance(raw, dict):
                raise ValueError(f"Expected a YAML mapping in {config_path}")
            values = {str(key).replace("-", "_"): val for key, val in raw.items()}
            if unknown := set(values) - _CONFIG_FIELDS:
                raise ValueError(
                    f"Unknown configuration key(s) in {config_path}: {sorted(unknown)}"
                )

    for key, val in overrides.items():
        if val is not None:
            values[key] = val
    if values.get("control_channel") == 0:
        values["control_channel"] = None

    return BridgeConfig(**values)


def parse_args(argv: list[str] | None = None) -> tuple[argparse.Namespace, BridgeConfig]:
    """Parse minimal CLI flags and merge them with config.yaml in the data directory."""
    parser = argparse.ArgumentParser(
        description="Expose a Philips Hue Entertainment Zone as E1.31 / DDP RGB fixtures."
    )
    parser.add_argument(
        "--pair",
        action="store_true",
        help="Pair with a Hue Bridge via link button and exit (also accepts 'pair').",
    )
    parser.add_argument("--bridge-ip", help="Hue Bridge IP address.")
    parser.add_argument(
        "--data-dir",
        default=None,
        help=(
            f"Data directory for auth, metadata, and config.yaml "
            f"(overrides ${DATA_DIR_ENV_VAR})."
        ),
    )
    parser.add_argument(
        "--protocol",
        choices=VALID_PROTOCOLS,
        default=None,
        help="Input protocol override: e131, ddp, or test.",
    )
    parser.add_argument(
        "--list-areas",
        action="store_true",
        help="List Entertainment Areas on the selected Hue Bridge and exit.",
    )
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "pair":
        args_list[0] = "--pair"
    args = parser.parse_args(args_list)

    settings = load_config(
        resolve_data_dir(args.data_dir),
        bridge_ip=args.bridge_ip,
        protocol=args.protocol,
    )
    return args, settings


def _select_area(
    configs: dict[str, EntertainmentConfiguration],
    area_id: str | None,
    area_name: str | None,
) -> EntertainmentConfiguration:
    """Select an EntertainmentConfiguration by ID, name, or first available."""
    if area_id:
        if area_id not in configs:
            sys.exit(f"Error: Entertainment Area ID '{area_id}' not found.")
        return configs[area_id]
    if area_name:
        if match := next(
            (c for c in configs.values() if c.name and area_name.lower() in c.name.lower()),
            None,
        ):
            return match
        sys.exit(f"Error: No Entertainment Area matching '{area_name}'.")
    return next(iter(configs.values()))


def main(argv: list[str] | None = None) -> None:
    """Run the hue-e131-bridge CLI entrypoint."""
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    args, settings = parse_args(argv)
    configure_data_dir(args.data_dir)

    if args.pair:
        pair_bridge(
            bridge_ip=settings.bridge_ip,
            timeout=DEFAULT_PAIR_TIMEOUT,
            data_dir=args.data_dir,
        )
        return

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    setup_logs(level=logging.WARNING)
    logging.getLogger("hue_entertainment_pykit").setLevel(logging.WARNING)

    bridges = Discovery().discover_bridges(settings.bridge_ip)
    if not bridges:
        sys.exit("Error: No Philips Hue Bridges found on the network. Run with --pair to link.")

    bridge: Bridge = next(iter(bridges.values()))
    entertainment = Entertainment(bridge)
    configs = entertainment.get_entertainment_configs()
    if not configs:
        sys.exit("Error: No Entertainment Areas configured on this Hue Bridge.")

    if args.list_areas:
        for cfg in configs.values():
            print(f"{cfg.id}  {cfg.name or 'Unnamed'} ({len(cfg.channels)} channels)")
        return

    config = _select_area(configs, settings.area_id, settings.area_name)
    streaming = Streaming(bridge, config, entertainment.get_ent_conf_repo())
    e131_bridge = E131HueBridge(streaming, config, settings)
    print(e131_bridge.format_patch_table())

    stop_event = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop_event.set())

    e131_bridge.start()
    try:
        stop_event.wait()
    finally:
        e131_bridge.stop()


if __name__ == "__main__":
    main()
