from apex.tournament.pipeline import _resolve_n_trials


def test_config_cannot_understate_current_variants():
    assert _resolve_n_trials({"n_trials": 1}, ["a", "b", "c"]) == 3


def test_default_equals_variant_count():
    assert _resolve_n_trials({}, ["a", "b"]) == 2


def test_program_trials_may_exceed_current_variants():
    assert _resolve_n_trials({"n_trials": 10}, ["a", "b"]) == 10


def test_zero_or_none_falls_back_to_variant_count():
    assert _resolve_n_trials({"n_trials": 0}, ["a", "b"]) == 2
    assert _resolve_n_trials({"n_trials": None}, ["a", "b"]) == 2