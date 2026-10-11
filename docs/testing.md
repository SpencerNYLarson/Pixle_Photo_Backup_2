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
| `PIXLE_SIM_ROOT` | persistent sim storage dir (survives across commands) |
| `PIXLE_CONFIG_DIR` | override config directory |
| `PIXLE_STATE_DIR` | override state directory |
| `PIXLE_FAKE_NOW` | fixed clock time (honored only when `PIXLE_DEVICE=sim`) |
| `PIXLE_ADB` | explicit adb executable path |

## Fake adb protocol

State file format, supported invocations, exit-code/timing scripting —
*(filled in M4)*

## Emulator setup

Docker + KVM route, AVD fixture spec — *(filled in M9)*

## Acceptance script (real Windows PC + Pixel)

Numbered steps and evidence format — *(filled in M8)*
