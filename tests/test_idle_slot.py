from now_spinning.idle_slot import ROTATION, IdleSlot, slot_after, slots_from


def test_the_rotation_runs_in_a_fixed_cycle() -> None:
    assert slots_from(IdleSlot.LISTENING) == ROTATION
    assert slots_from(IdleSlot.ORIGINS) == (IdleSlot.ORIGINS, *ROTATION[:-1])


def test_the_slot_after_the_last_is_the_first() -> None:
    assert slot_after(IdleSlot.ORIGINS) == IdleSlot.LISTENING
