from datetime import UTC, datetime

import pytest

from georing import fit


def test_the_slots_are_read_as_every_command_reads_them():
    from georing.cli import parse_slot

    assert parse_slot("2026-11-10T09") == datetime(2026, 11, 10, 9, tzinfo=UTC)
    assert parse_slot("2026-11-10T09:00+02:00") == datetime(2026, 11, 10, 7, tzinfo=UTC)


@pytest.mark.parametrize("argv, said", [
    (["--check", "2026-11-10T09"], "no Slot to learn from"),
    (["--himawari", "2026-11-10T09", "--check", "2026-11-10T09:00+00:00"], "learnt from and only measured: 2026-11-10T09"),
])
def test_a_fit_learns_from_some_slots_and_measures_others(argv, said, capsys):
    with pytest.raises(SystemExit):
        fit.main(argv)
    assert said in capsys.readouterr().err


@pytest.mark.parametrize("failure", ["empty", "nonfinite", "degenerate", "evaluate", "write"])
def test_failed_fit_preserves_the_recipe_table(tmp_path, monkeypatch, failure):
    import numpy as np

    from georing import compare

    original = tmp_path / "table.npz"
    original.write_bytes(b"previous")
    monkeypatch.setattr(fit, "TABLE", original)
    monkeypatch.setattr(fit.os, "_exit", lambda code: pytest.fail("unexpected exit"))
    monkeypatch.setattr(compare, "tool_environment", lambda *args: None)
    x = np.random.default_rng(42).uniform(1, 100, (3, 500))
    if failure == "empty":
        x = x[:, :0]
    elif failure == "nonfinite":
        x[0, 0] = np.nan
    elif failure == "degenerate":
        x[:] = 1
    elif failure == "evaluate":
        def fail(*args):
            raise ValueError("evaluation failed")

        monkeypatch.setattr(fit, "errors", fail)
    elif failure == "write":
        def fail_write(path, **kwargs):
            path.write_bytes(b"incomplete")
            raise OSError("disk full")

        monkeypatch.setattr(np, "savez_compressed", fail_write)
    monkeypatch.setattr(fit, "pairs", lambda *args: (x, x))
    with pytest.raises((ValueError, OSError)):
        fit.main(["--work", str(tmp_path), "--meteosat-0", "2026-11-10T09"])
    assert original.read_bytes() == b"previous"
