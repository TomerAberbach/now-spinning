from record_keeper.config import StateConfig
from record_keeper.models import State
from record_keeper.state.machine import StateMachine

# Fixed floor for deterministic classification. With the defaults:
#   silence_threshold = -55, music_threshold = -35, floor margin = 6.
# So at floor = -75: "above floor" means level > -69.
FLOOR = -75.0
DT = 0.1  # 100 ms analysis frames

MUSIC = -20.0  # >= music threshold
LEAD_IN = -50.0  # not silent, not music: a needle-drop / lead-in groove
SURFACE = -65.0  # quiet, but above the floor → surface noise / run-out
SILENCE = -90.0  # true silence, at/below the floor


def drive(machine, segments):
    """Feed (level, seconds, at_end_of_side) segments; collect transitions.

    Returns the ordered list of target states the machine transitioned into.
    """
    transitions = []
    t = 0.0
    for level, seconds, at_end in segments:
        steps = max(1, round(seconds / DT))
        for _ in range(steps):
            transition = machine.step(level, FLOOR, t, at_end_of_side=at_end)
            if transition is not None:
                transitions.append(transition.next)
            t += DT
    return transitions


def test_full_session_transition_order():
    machine = StateMachine(StateConfig())
    order = drive(
        machine,
        [
            (SILENCE, 1.0, False),  # idle, no spurious transition
            (LEAD_IN, 0.8, False),  # needle drop (after 0.5s debounce)
            (MUSIC, 1.0, False),  # track 1 playing
            (SURFACE, 2.0, False),  # inter-track gap (< 4s), expect resume
            (MUSIC, 1.0, False),  # track 2 playing
            (SURFACE, 7.0, True),  # last track: run-out groove (> 6s, surface)
            (SILENCE, 9.0, True),  # surface noise gone → idle (> 8s)
        ],
    )
    assert order == [
        State.NEEDLE_DOWN,
        State.PLAYING,
        State.INTER_TRACK_SILENCE,
        State.PLAYING,
        State.RUN_OUT_GROOVE,
        State.IDLE,
    ]


def test_expected_silences_do_not_transition():
    machine = StateMachine(StateConfig(), initial=State.PLAYING)
    # A 3-second inter-track gap (< inter_track_max_silence=4) then resume must
    # produce exactly one gap and one resume — no spurious run-out/stopped.
    order = drive(
        machine,
        [
            (MUSIC, 0.5, False),
            (SURFACE, 3.0, False),
            (MUSIC, 0.5, False),
        ],
    )
    assert order == [State.INTER_TRACK_SILENCE, State.PLAYING]


def test_needle_drop_debounce_rejects_brief_blip():
    machine = StateMachine(StateConfig())
    # A blip shorter than needle_drop_debounce (0.5s) must not leave idle.
    order = drive(
        machine,
        [
            (SILENCE, 0.5, False),
            (LEAD_IN, 0.2, False),  # too brief
            (SILENCE, 1.0, False),
        ],
    )
    assert order == []
    assert machine.state is State.IDLE


def test_stopped_when_true_silence_mid_side():
    machine = StateMachine(StateConfig(), initial=State.PLAYING)
    # Abrupt true silence while NOT at end of side → inter-track, then (since it
    # outlasts idle_confirm and has no surface noise) stopped, then idle.
    order = drive(
        machine,
        [
            (MUSIC, 0.5, False),
            (SILENCE, 9.0, False),  # > idle_confirm_silence, no surface noise
            (SILENCE, 9.0, False),
        ],
    )
    assert State.STOPPED in order
    assert order[0] is State.INTER_TRACK_SILENCE


def test_run_out_requires_surface_noise_else_stopped():
    machine = StateMachine(StateConfig(), initial=State.PLAYING)
    # At end of side but true silence (no surface noise) → stopped, not run-out.
    order = drive(machine, [(MUSIC, 0.5, True), (SILENCE, 9.0, True)])
    assert State.RUN_OUT_GROOVE not in order
    assert State.STOPPED in order
