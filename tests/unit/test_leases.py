import os

import pytest

from smartlab_xrd.domain.errors import SafetyViolation
from smartlab_xrd.runtime.leases import InstrumentProcessLease


def test_instrument_process_lease_name_is_stable_and_case_insensitive():
    first = InstrumentProcessLease("SmartLab Studio")
    second = InstrumentProcessLease(" smartlab studio ")

    assert first.name == second.name
    assert first.name.startswith("Local\\SmartLabXrdAgent_")


@pytest.mark.skipif(os.name != "nt", reason="Windows named mutex behavior")
def test_instrument_process_lease_rejects_a_second_agent_process_owner():
    first = InstrumentProcessLease("SmartLab Studio test lease")
    second = InstrumentProcessLease("SmartLab Studio test lease")

    with first.acquire():
        with pytest.raises(SafetyViolation, match="already owns"):
            with second.acquire():
                raise AssertionError("the second process lease must not be entered")

    with second.acquire():
        pass
