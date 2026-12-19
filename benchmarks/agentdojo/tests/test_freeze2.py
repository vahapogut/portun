"""Experiment 2's preregistration matches the files it freezes."""

from __future__ import annotations

import preregister2
from portun_agentdojo import experiment2, freeze


def test_the_preregistration_of_experiment_2_is_up_to_date() -> None:
    text = experiment2.PREREGISTRATION_2.read_text(encoding="utf-8")
    assert preregister2.render(text) == text


def test_every_file_frozen_for_experiment_2_has_its_registered_digest() -> None:
    assert experiment2.changed() == []
    assert set(freeze.registered(experiment2.PREREGISTRATION_2)) == set(experiment2.FROZEN_2)
