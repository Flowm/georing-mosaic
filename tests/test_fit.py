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
