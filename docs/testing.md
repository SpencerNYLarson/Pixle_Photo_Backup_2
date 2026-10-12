# Testing — tiers, environment, acceptance

How v2 is tested without a phone. Roadmap and rationale: [plan.md](plan.md).

## Tiers

| Tier | Proves | Needs |
|---|---|---|
| `tests/unit/` | wait math, dedup keys, state transitions, NFC, path guards, config validation | nothing |
| `tests/integration/` | full push -> wait -> finalize -> cleanup, crash recovery, dry-run, mixed batches, unicode names | nothing (SimDevice + fake clock) |
| `tests/adapter/` | adb argv construction, `df`/`find` parsing, retries | fake adb script |
| `tests/contract/` | one Device-conformance suite vs sim + fake adb always; emulator opt-in | sim: nothing; emulator: docker + KVM |
| `tests/emulator/` | real adb + real Android shell (`tar`, `find`, `rm`, `df`) | Android SDK + docker `--device /dev/kvm` |

## Running

    .venv/bin/python -m pytest              # local tiers
    .venv/bin/python -m pytest tests/unit

Emulator and Windows-only tests are off by default.

## Environment contract (test/dev overrides)

| Variable | Meaning |
|---|---|
| `PIXLE_DEVICE=sim` | use SimDevice instead of adb |
| `PIXLE_SIM_ROOT` | persistent sim storage dir (default: `<state_dir>/sim`) |
| `PIXLE_CONFIG_DIR` | override config directory |
| `PIXLE_STATE_DIR` | override state directory |
| `PIXLE_FAKE_NOW` | fixed clock, ISO-8601 with offset (honored only when `PIXLE_DEVICE=sim`) |
| `PIXLE_ADB` | explicit adb executable path |

## Fake adb protocol

`tools/fake_adb/fake_adb` (POSIX shim) / `fake_adb.cmd` (Windows shim) wrap
`fake_adb.py`; a real directory backs the fake device, so pushed bytes and tar
extraction are genuine. Point `FAKE_ADB_STATE` at a per-test JSON state file.

State file schema:

| Field | Meaning |
|---|---|
| `serial` | the one device the fake plays |
| `state` | `device` / `offline` / `unauthorized` / other (reported by `get-state`, gates every op) |
| `attached` | `false` makes every op fail with "device not found"; `devices` lists nothing |
| `free_bytes` | reported by `df -k` (rounded down to KiB) |
| `device_root` | directory that stands in for `/` |
| `capabilities` | `{command: bool}` for `command -v` probes |
| `fail_next` | `{key: count}` one-shot failures for retry tests |
| `delay_ms` | `{key: milliseconds}` per-call latency (for timeout tests) |
| `calls` | every invocation appended as `{key, argv}` (for argv assertions) |

Supported invocations: `devices`, `-s S get-state`, `-s S wait-for-device`,
`-s S push LOCAL REMOTE`, `-s S shell` with `mkdir -p`, `df -k`, `find -type f`,
`find -mindepth 1 -type d -empty -delete`, `rm -f`, `command -v X`,
`cd D && tar -xzf A`, and `true`. `pull` is deliberately rejected: the v2
device contract has no pull.

Operation keys used by `fail_next`/`delay_ms`/`calls`: `devices`, `state`,
`wait`, `push`, `mkdir`, `df`, `find`, `prune`, `rm`, `capability`, `noop`.

## Emulator setup

Docker + KVM route, AVD fixture spec — *(filled in M9)*

## Acceptance script (real Windows PC + Pixel)

Numbered steps and evidence format — *(filled in M8)*
