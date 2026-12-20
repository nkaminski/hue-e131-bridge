# AGENTS.md

Guidelines, architecture notes, and hardware constraints for coding agents working on `hue-e131-bridge`.

## Architecture

- [`src/hue_e131_bridge/bridge.py`](src/hue_e131_bridge/bridge.py): `BridgeConfig` (validated frozen dataclass) and `E131HueBridge` (RGB-only frame mapping, desk-enable control channel including `control_channel = -1` auto-enable mode, rate-limiting, deduplication, and inactivity watchdog).
- [`src/hue_e131_bridge/protocols/`](src/hue_e131_bridge/protocols/): One module, class, and receive thread per input protocol sharing the [`ProtocolReceiver`](src/hue_e131_bridge/protocols/base.py) ABC: [`e131.py`](src/hue_e131_bridge/protocols/e131.py) (`E131Receiver`), [`ddp.py`](src/hue_e131_bridge/protocols/ddp.py) (`DDPReceiver`, UDP `4048`), and [`test_chase.py`](src/hue_e131_bridge/protocols/test_chase.py) (`TestChaseReceiver`). Runs one protocol at a time.
- [`src/hue_e131_bridge/cli.py`](src/hue_e131_bridge/cli.py): Minimal CLI entrypoint (`hue-e131-bridge`) and YAML configuration loader (`config.yaml` / `config.yml` in the data directory; tuning options live in YAML, operational flags `--pair`, `--bridge-ip`, `--data-dir`, `--protocol`, `--list-areas` on CLI).
- [`src/hue_e131_bridge/pairing.py`](src/hue_e131_bridge/pairing.py): Local Hue Bridge link-button pairing (no cloud discovery) and `HUE_E131_DATA_DIR` configuration.
- [`config.example.yaml`](config.example.yaml): Annotated example YAML configuration for the data directory.
- [`Containerfile`](Containerfile), [`quadlet/hue-e131-bridge.container`](quadlet/hue-e131-bridge.container), [`quadlet/hue-e131-ctl`](quadlet/hue-e131-ctl), [`.github/workflows/ci-publish.yml`](.github/workflows/ci-publish.yml): Podman container image (`docker.io/library/python:3.14-slim`), hardened rootless Quadlet systemd service (`ReadOnly=true`, `DropCapability=ALL`, `NoNewPrivileges=true`, pinned GHCR tag), and multi-arch GHCR publish workflow.

## Code Style & Conventions

Follow idioms from major Python projects (**Home Assistant `homeassistant/core`**, **NumPy**): prioritize conciseness, clear module boundaries, and readability over boilerplate or speculative abstraction.

- **Single source of truth for config:** Keep runtime settings in the frozen `BridgeConfig` dataclass and `config.yaml` rather than duplicating option lists across CLI flags, defaults dicts, and multi-argument constructors.
- **One module, class, and receive thread per protocol:** Put each input protocol in its own file under `src/hue_e131_bridge/protocols/` inheriting from `ProtocolReceiver` (including `test` mode as a protocol).
- **Avoid redundant entrypoints and dead configurability:** Prefer one clean CLI command and only expose knobs that are genuinely useful (e.g., RGB-only color space, one active protocol at a time).
- **Concise imperative docstrings (PEP 257):** Single-line imperative docstrings (`"""Return the active socket."""`); no redundant `Args:`/`Returns:` boilerplate repeating type annotations.
- **Flat control flow & guard clauses:** Prefer early `return` / `continue` over deep nesting, and `contextlib.suppress(...)` over `try ... except ...: pass`.
- **Modern type annotations:** Use built-in generics (`list[...]`, `dict[...]`, `tuple[...]`) and union syntax (`X | None`), not legacy `typing.List`/`Optional`/`Union`. Import shared color types (`RGBColor`) from `hue_entertainment_pykit`.
- **Named constants:** Hoist magic numbers, timeouts, DMX bounds, and defaults to module-level `UPPER_CASE` constants.
- **Public helper types:** Avoid leading underscores on named types like `FixturePatch`.
- **Focused tests:** Centralize mocks and `addCleanup` in `setUp()` in [`tests/test_bridge.py`](tests/test_bridge.py).

### Verification Commands

All changes must pass with `0` flake8 issues, `10.00/10` pylint score, and passing unit tests:

```bash
.venv/bin/flake8 --max-line-length=100 src tests
.venv/bin/pylint src tests
.venv/bin/python -m unittest discover -s tests -v
```

## Philips Hue Hardware & Performance Constraints

- **One active Entertainment stream per Hue Bridge:** Hue Bridge hardware only permits a single active Entertainment DTLS stream per bridge at a time. Do not add multi-area concurrent streaming on one bridge.
- **Native 25 Hz (40 ms) Zigbee clock:** The Hue Bridge broadcasts Entertainment updates over Zigbee on a fixed `40 ms` tick. `DEFAULT_FPS = 25.0` matches this clock so consecutive frames do not overwrite each other before Zigbee transmission.
- **Bulb firmware smoothing (~50–70 ms):** Hue bulbs apply internal transition smoothing even in Entertainment mode; full-amplitude black-to-white strobing tops out around `~6.25 Hz` (`80 ms` ON / `80 ms` OFF = `2` Zigbee ticks per phase). Do not over-complicate the software transport trying to beat this hardware limit.
- **Rate-limit ordering in `handle_dmx_data`:** Check `elapsed < self.min_interval` *before* updating `self._last_colors` so sub-interval DMX transitions are never swallowed and marked as already sent.
- **Atomic multi-channel frames:** Always dispatch all fixture colors in a single `{channel_id: (r, g, b)}` mapping to `Streaming.set_input()` rather than per-channel packets. Fixtures are sorted left-to-right by `(position.x, position.y, position.z, channel_id)`.
- **Release behavior:** Releasing the stream calls `Streaming.stop_stream()`, which lets the Hue Bridge restore lights to their pre-Entertainment household state.

## Dependency & Container Notes

- **PyKit fork & DTLS 1.2 cipher:** Python 3.13/3.14 support and multi-channel `set_input()` mappings come from `nkaminski/hue-entertainment-pykit` branch `feat/pyopenssl-dtls` (replaces `python-mbedtls` with `pyOpenSSL`). OpenSSL 4.1+ requires pinning DTLS 1.2 (`0xFEFD`) and negotiating `PSK-AES128-GCM-SHA256`, which Hue Bridge firmware requires.
- **Podman networking:** `Network=host` is required in Quadlet for DDP (`UDP 4048`), E1.31 UDP multicast (`239.255.0.x:5568`), Hue DTLS (`UDP 2100`), and Hue mDNS discovery (`224.0.0.251:5353`). Keep `WORKDIR /data` so both `HUE_E131_DATA_DIR` and `hue-entertainment-pykit`'s relative `logs/` directory reside on the mounted volume (`:rw,Z`).
