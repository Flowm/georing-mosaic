from datetime import UTC, datetime

import numpy as np
import pytest

from georing import fit


def test_the_slots_are_read_as_every_command_reads_them():
    from georing.cli import parse_slot

    assert parse_slot("2026-11-10T09") == datetime(2026, 11, 10, 9, tzinfo=UTC)
    assert parse_slot("2026-11-10T09:00+02:00") == datetime(2026, 11, 10, 7, tzinfo=UTC)


@pytest.mark.parametrize(
    "argv, said",
    [
        (["--check", "2026-11-10T09"], "no Slot to learn from"),
        (
            ["--himawari", "2026-11-10T09", "--check", "2026-11-10T09:00+00:00"],
            "learnt from and only measured: 2026-11-10T09",
        ),
    ],
)
def test_a_fit_learns_from_some_slots_and_measures_others(argv, said, capsys):
    with pytest.raises(SystemExit):
        fit.main(argv)
    assert said in capsys.readouterr().err


@pytest.fixture
def fit_pixels(tmp_path, monkeypatch):
    from georing import compare

    original = tmp_path / "table.npz"
    original.write_bytes(b"previous")
    monkeypatch.setattr(fit, "TABLE", original)
    monkeypatch.setattr(fit.os, "_exit", lambda code: pytest.fail("unexpected exit"))
    monkeypatch.setattr(compare, "tool_environment", lambda *args: None)
    return np.random.default_rng(42).uniform(1, 100, (3, 500))


@pytest.mark.parametrize(
    "failure, message",
    [
        ("empty", "nonempty triples"),
        ("nonfinite", "Non-finite training pixels"),
        ("degenerate", "Too few independent pixel pairs"),
        ("evaluate", "evaluation failed"),
        ("write", "disk full"),
    ],
)
def test_failed_fit_preserves_the_recipe_table(tmp_path, monkeypatch, fit_pixels, failure, message):
    x = fit_pixels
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
    with pytest.raises((ValueError, OSError), match=message):
        fit.main(["--work", str(tmp_path), "--meteosat-0", "2026-11-10T09"])
    assert fit.TABLE.read_bytes() == b"previous"


def test_a_successful_fit_replaces_the_table_after_evaluation(tmp_path, monkeypatch, fit_pixels):
    monkeypatch.setattr(fit, "pairs", lambda *args: (fit_pixels, fit_pixels))
    exits = []
    monkeypatch.setattr(fit.os, "_exit", exits.append)
    fit.main(["--work", str(tmp_path), "--meteosat-0", "2026-11-10T09", "--check", "2026-11-10T13"])
    assert exits == [0]
    with np.load(fit.TABLE) as saved:
        assert saved["centres"].shape == (3, fit.BINS)
        assert saved["table"].shape == (3, fit.BINS, fit.BINS, fit.BINS)
        assert np.isfinite(saved["table"]).all()
