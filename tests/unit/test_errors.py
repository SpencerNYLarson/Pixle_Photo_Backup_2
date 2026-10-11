from pixle_backup.core.errors import (
    ConfigError,
    ExitCode,
    PathGuardError,
    StateError,
    WaitNotElapsedError,
)


def test_exit_code_table_matches_design_doc() -> None:
    assert [int(code) for code in ExitCode] == [0, 2, 3, 4, 5, 6, 7]


def test_typed_errors_carry_exit_codes() -> None:
    assert ConfigError.exit_code is ExitCode.PREFLIGHT_FAILED
    assert StateError.exit_code is ExitCode.STATE_INCONSISTENT
    assert PathGuardError.exit_code is ExitCode.STATE_INCONSISTENT
    assert WaitNotElapsedError.exit_code is ExitCode.WAIT_NOT_ELAPSED
