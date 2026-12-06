"""Kick beater-bounce filter.

A second kick is dropped only when it is close to the last kick that was
actually forwarded and noticeably quieter. A dropped bounce does not refresh
that reference, and the note-off that belongs to the dropped note-on is
dropped with it. Time is injected; nothing waits for a later message.
"""

import logging

import mido
import pytest

import midi_processor
from midi_processor import (
    KICK_BOUNCE_VELOCITY_PERCENT,
    KICK_DOUBLE_HIT_FILTER_ENABLED,
    KICK_DOUBLE_HIT_WINDOW_MS,
    KICK_NOTES,
    MidiProcessor,
    kick_filter_enabled_for_cli,
    parse_args,
    resolve_kick_filter_enabled,
)


def note_on(note, velocity=100, channel=9, time=0):
    return mido.Message(
        'note_on', channel=channel, note=note, velocity=velocity, time=time,
    )


def note_off(note, velocity=0, channel=9, time=0):
    return mido.Message(
        'note_off', channel=channel, note=note, velocity=velocity, time=time,
    )


def cc(value, channel=0):
    return mido.Message('control_change', channel=channel, control=4, value=value)


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def proc(clock):
    return MidiProcessor(clock=clock)


def test_filter_defaults():
    assert KICK_DOUBLE_HIT_FILTER_ENABLED is True
    assert KICK_NOTES == frozenset({35, 36})
    assert KICK_DOUBLE_HIT_WINDOW_MS == 1000
    assert KICK_BOUNCE_VELOCITY_PERCENT == 80


def test_default_clock_is_monotonic_and_filter_starts_enabled():
    proc = MidiProcessor()
    assert proc.clock is midi_processor.time.monotonic
    assert proc.kick_filter_enabled is True


def test_constant_is_read_when_the_processor_is_created(monkeypatch, clock):
    monkeypatch.setattr(midi_processor, 'KICK_DOUBLE_HIT_FILTER_ENABLED', False)
    proc = MidiProcessor(clock=clock)
    quiet = note_on(36, 10)
    assert proc.process(note_on(36, 100))[0].velocity == 100
    clock.advance(0.05)
    assert proc.process(quiet) == [quiet]


class TestBounceDecision:
    def test_first_kick_is_forwarded_unchanged(self, proc):
        hit = note_on(36, 1, channel=9, time=4)
        forwarded = proc.process(hit)
        assert forwarded == [hit]
        assert forwarded[0] is hit

    def test_quiet_hit_inside_the_window_is_dropped_on_arrival(self, proc, clock):
        hit = note_on(36, 100, channel=9)
        bounce = note_on(36, 40, channel=9)
        snare = note_on(38, 20, channel=9)
        assert proc.process(hit) == [hit]
        clock.advance(0.15)
        # The bounce is decided in this call. The next note is not held behind it.
        assert proc.process(bounce) == []
        assert proc.process(snare) == [snare]

    def test_exact_window_and_velocity_boundaries(self, proc, clock):
        assert proc.process(note_on(36, 100))[0].velocity == 100
        clock.advance(KICK_DOUBLE_HIT_WINDOW_MS / 1000.0)
        # Exactly the percent of velocity 100.
        assert proc.process(note_on(36, KICK_BOUNCE_VELOCITY_PERCENT)) == []
        clock.advance(0.001)  # one millisecond past the window
        kept = note_on(36, 1)
        assert proc.process(kept) == [kept]

    def test_one_step_outside_each_boundary_is_kept(self, clock):
        at_velocity = MidiProcessor(clock=clock)
        at_velocity.process(note_on(36, 100))
        clock.advance(0.1)
        louder_than_ratio = note_on(36, KICK_BOUNCE_VELOCITY_PERCENT + 1)
        assert at_velocity.process(louder_than_ratio) == [louder_than_ratio]

        past_window = MidiProcessor(clock=FakeClock())
        past_window.process(note_on(36, 100))
        past_window.clock.advance(KICK_DOUBLE_HIT_WINDOW_MS / 1000.0 + 0.001)
        quiet = note_on(36, 40)
        assert past_window.process(quiet) == [quiet]

    def test_full_velocity_kick_uses_integer_percent(self, proc, clock):
        # Greatest velocity v where v * 100 <= 127 * percent.
        limit = 127 * KICK_BOUNCE_VELOCITY_PERCENT // 100
        proc.process(note_on(36, 127))
        clock.advance(0.05)
        assert proc.process(note_on(36, limit)) == []
        kept = note_on(36, limit + 1)
        assert proc.process(kept) == [kept]

    def test_a_real_double_is_kept_and_becomes_the_reference(self, proc, clock):
        first = note_on(36, 100, channel=9)
        second = note_on(36, 90, channel=9)
        bounce = note_on(36, 40, channel=9)
        assert proc.process(first) == [first]
        clock.advance(0.10)
        assert proc.process(second) == [second]
        clock.advance(0.15)  # 250 ms after the first, 150 ms after the second
        assert proc.process(bounce) == []
        off_first = note_off(36, channel=9)
        off_second = note_off(36, channel=9)
        off_bounce = note_off(36, channel=9)
        assert proc.process(off_first) == [off_first]
        assert proc.process(off_second) == [off_second]
        assert proc.process(off_bounce) == []

    def test_equal_and_slightly_quieter_hits_are_kept(self, proc, clock):
        proc.process(note_on(36, 100))
        clock.advance(0.05)
        same = note_on(36, 100)
        assert proc.process(same) == [same]
        clock.advance(0.05)
        almost = note_on(36, KICK_BOUNCE_VELOCITY_PERCENT + 1)
        assert proc.process(almost) == [almost]

    def test_dropped_bounce_does_not_reset_the_reference(self, proc, clock):
        hit = note_on(36, 100, channel=9)
        bounce = note_on(36, 40, channel=9)
        later = note_on(36, 20, channel=9)
        assert proc.process(hit) == [hit]
        clock.advance(min(0.18, KICK_DOUBLE_HIT_WINDOW_MS / 1000.0))
        assert proc.process(bounce) == []
        # One full window after the bounce: still inside that window, so vel 20
        # would be dropped if the bounce had become the reference. Measured from
        # the accepted hit it is past the window, so it is kept.
        clock.advance(KICK_DOUBLE_HIT_WINDOW_MS / 1000.0)
        assert proc.process(later) == [later]

    def test_several_bounces_stay_tied_to_the_accepted_hit(self, proc, clock):
        hit = note_on(36, 110, channel=9)
        assert proc.process(hit) == [hit]
        for delay, velocity in ((0.16, 30), (0.02, 25), (0.01, 20)):
            clock.advance(delay)
            assert proc.process(note_on(36, velocity, channel=9)) == []
        offs = [note_off(36, channel=9) for _ in range(4)]
        assert proc.process(offs[0]) == [offs[0]]
        assert proc.process(offs[1]) == []
        assert proc.process(offs[2]) == []
        assert proc.process(offs[3]) == []

    def test_quiet_hit_outside_the_window_is_a_new_reference(self, proc, clock):
        proc.process(note_on(36, 40))
        clock.advance(KICK_DOUBLE_HIT_WINDOW_MS / 1000.0 + 0.05)
        second = note_on(36, 20)
        assert proc.process(second) == [second]
        clock.advance(0.1)
        assert proc.process(note_on(36, 10)) == []


class TestNoteOffPairing:
    def test_note_off_before_the_bounce_is_forwarded_and_bounce_off_is_dropped(self, proc, clock):
        hit = note_on(36, 110, channel=9)
        hit_off = note_off(36, 0, channel=9)
        bounce = note_on(36, 40, channel=9)
        bounce_off = note_off(36, 0, channel=9)
        assert proc.process(hit) == [hit]
        assert proc.process(hit_off) == [hit_off]
        clock.advance(0.18)
        assert proc.process(bounce) == []
        assert proc.process(bounce_off) == []

    def test_long_gate_note_offs_stay_paired_in_order(self, proc, clock):
        hit = note_on(36, 110, channel=9)
        bounce = note_on(36, 40, channel=9)
        hit_off = note_off(36, 0, channel=9)
        bounce_off = note_off(36, 0, channel=9)
        assert proc.process(hit) == [hit]
        clock.advance(0.18)
        assert proc.process(bounce) == []
        assert proc.process(hit_off) == [hit_off]
        assert proc.process(bounce_off) == []

    def test_velocity_zero_note_on_pairs_as_a_note_off(self, proc, clock):
        proc.process(note_on(36, 100, channel=9))
        clock.advance(0.05)
        assert proc.process(note_on(36, 30, channel=9)) == []
        release = note_on(36, 0, channel=9)
        assert proc.process(release) == [release]
        assert proc.process(note_off(36, channel=9)) == []

    def test_unmatched_note_off_is_forwarded(self, proc):
        stray = note_off(36, 0, channel=9)
        assert proc.process(stray) == [stray]
        proc.process(note_on(36, 80))
        off = note_off(36)
        assert proc.process(off) == [off]
        extra = note_off(36)
        assert proc.process(extra) == [extra]

    def test_velocity_zero_note_on_with_no_history_is_forwarded(self, proc):
        msg = note_on(36, 0, channel=2)
        assert proc.process(msg) == [msg]


class TestScope:
    def test_other_notes_are_not_filtered(self, proc, clock):
        proc.process(note_on(36, 120))
        clock.advance(0.05)
        for note in (38, 42, 46, 48):
            msg = note_on(note, 10, channel=9)
            assert proc.process(msg) == [msg]

    def test_notes_and_channels_are_independent(self, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'KICK_NOTES', frozenset({35, 36}))
        proc = MidiProcessor(clock=clock)
        assert proc.process(note_on(36, 100, channel=9))[0].note == 36
        other_note = note_on(35, 15, channel=9)
        other_channel = note_on(36, 15, channel=0)
        assert proc.process(other_note) == [other_note]
        assert proc.process(other_channel) == [other_channel]
        assert proc.process(note_on(36, 15, channel=9)) == []

    def test_ddti_factory_kick_matches_the_midi_monitor_trace(self, proc, clock):
        # MIDI Monitor, middle C as C3: channel 10, note B0 is note 35.
        # 13:50:18.109 Note On 10 B0 44, Note Off immediately
        # 13:50:18.259 Note On 10 B0 31, Note Off immediately
        # 31 is about 70% of 44, 150 ms later.
        hit = note_on(35, 44, channel=9)
        hit_off = note_off(35, 0, channel=9)
        bounce = note_on(35, 31, channel=9)
        bounce_off = note_off(35, 0, channel=9)
        assert proc.process(hit) == [hit]
        assert proc.process(hit_off) == [hit_off]
        clock.advance(0.150)
        assert proc.process(bounce) == []
        assert proc.process(bounce_off) == []

    def test_configured_note_is_filtered(self, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'KICK_NOTES', frozenset({35, 40}))
        proc = MidiProcessor(clock=clock)
        proc.process(note_on(35, 100))
        clock.advance(0.05)
        assert proc.process(note_on(35, 20)) == []
        # 36 is not in this set, even when it looks like a bounce.
        plain = note_on(36, 100)
        quiet = note_on(36, 10)
        assert proc.process(plain) == [plain]
        assert proc.process(quiet) == [quiet]
        proc.process(note_on(40, 90))
        assert proc.process(note_on(40, 10)) == []

    def test_window_and_percent_constants_are_read_live(self, proc, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'KICK_DOUBLE_HIT_WINDOW_MS', 100)
        monkeypatch.setattr(midi_processor, 'KICK_BOUNCE_VELOCITY_PERCENT', 80)
        proc.process(note_on(36, 100))
        clock.advance(0.1)  # exactly the tightened window, and 80% of 100
        assert proc.process(note_on(36, 80)) == []
        clock.advance(0.001)
        kept = note_on(36, 10)
        assert proc.process(kept) == [kept]

    def test_hihat_splash_and_chick_win_over_the_kick_set(self, proc, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'KICK_NOTES', frozenset({21, 23, 36, 62}))
        proc.process(cc(0))
        assert proc.process(note_on(21, 10, channel=0)) == []
        splash = proc.process(note_on(23, 10, channel=4))
        assert splash[0].note == 23 and splash[0].channel == 9
        first = proc.process(note_on(62, 100, channel=0))
        clock.advance(0.05)
        second = proc.process(note_on(62, 10, channel=0))
        assert first[0].note == 60 and second[0].note == 60
        assert second[0].velocity == 10

    def test_filter_does_not_change_pedal_or_hihat_output(self, clock):
        on = MidiProcessor(clock=clock, kick_filter_enabled=True)
        off = MidiProcessor(clock=clock, kick_filter_enabled=False)
        messages = [
            cc(60),
            note_on(62, 70, channel=2),
            note_on(8, 40, channel=2),
            note_off(62, 0, channel=2),
            note_off(8, 0, channel=2),
            note_on(23, 50, channel=1),
            note_off(23, 0, channel=1),
            note_on(21, 127, channel=9),
            note_on(38, 20, channel=9),
            cc(0),
        ]
        for msg in messages:
            assert on.process(msg) == off.process(msg)

    def test_clock_is_read_only_for_a_real_kick_note_on(self):
        reads = []

        def clock():
            reads.append(1)
            return 0.0

        proc = MidiProcessor(clock=clock)
        proc.process(cc(10))
        proc.process(note_on(38, 10))
        proc.process(note_off(36))
        proc.process(note_on(36, 0))
        assert reads == []
        proc.process(note_on(36, 100))
        assert reads == [1]

    def test_disabled_filter_does_not_read_the_clock_or_drop_anything(self):
        def boom():
            raise AssertionError('clock should not be read when the filter is off')

        proc = MidiProcessor(clock=boom, kick_filter_enabled=False)
        hit = note_on(36, 100, channel=9)
        bounce = note_on(36, 10, channel=9)
        hit_off = note_off(36, channel=9)
        bounce_off = note_off(36, channel=9)
        assert proc.process(hit) == [hit]
        assert proc.process(bounce) == [bounce]
        assert proc.process(hit_off) == [hit_off]
        assert proc.process(bounce_off) == [bounce_off]


class TestLogging:
    def test_only_dropped_hits_are_logged_at_debug(self, proc, clock, caplog):
        caplog.set_level(logging.DEBUG, logger='midi_processor')
        proc.process(note_on(36, 100, channel=9))
        clock.advance(0.15)
        assert proc.process(note_on(36, 40, channel=9)) == []
        assert 'dropped kick note=36 ch=9 vel=40 prev_vel=100 dt_ms=150.0' in caplog.text
        caplog.clear()
        clock.advance(KICK_DOUBLE_HIT_WINDOW_MS / 1000.0)
        proc.process(note_on(36, 10, channel=9))
        assert caplog.text == ''


class TestSwitch:
    @pytest.mark.parametrize('raw', ['0', 'false', 'FALSE', 'no', 'off', ' Off '])
    def test_env_disables(self, raw):
        assert resolve_kick_filter_enabled({'KICK_DOUBLE_HIT_FILTER': raw}) is False

    @pytest.mark.parametrize('raw', ['1', 'true', 'yes', 'on', ' YES '])
    def test_env_enables(self, raw, monkeypatch):
        monkeypatch.setattr(midi_processor, 'KICK_DOUBLE_HIT_FILTER_ENABLED', False)
        assert resolve_kick_filter_enabled({'KICK_DOUBLE_HIT_FILTER': raw}) is True

    def test_missing_or_unknown_env_uses_the_constant(self, monkeypatch):
        assert resolve_kick_filter_enabled({}) is True
        assert resolve_kick_filter_enabled({'KICK_DOUBLE_HIT_FILTER': ''}) is True
        assert resolve_kick_filter_enabled({'KICK_DOUBLE_HIT_FILTER': 'maybe'}) is True
        monkeypatch.setattr(midi_processor, 'KICK_DOUBLE_HIT_FILTER_ENABLED', False)
        assert resolve_kick_filter_enabled({}) is False
        assert resolve_kick_filter_enabled({'KICK_DOUBLE_HIT_FILTER': 'maybe'}) is False

    def test_cli_overrides_env(self):
        disabled = parse_args(['--no-kick-filter'])
        enabled = parse_args(['--kick-filter'])
        default = parse_args([])
        assert kick_filter_enabled_for_cli(
            disabled, {'KICK_DOUBLE_HIT_FILTER': '1'},
        ) is False
        assert kick_filter_enabled_for_cli(
            enabled, {'KICK_DOUBLE_HIT_FILTER': '0'},
        ) is True
        assert kick_filter_enabled_for_cli(default, {}) is True
        assert parse_args(['--debug']).debug is True

    def test_both_cli_flags_are_rejected(self):
        with pytest.raises(SystemExit) as exc:
            parse_args(['--kick-filter', '--no-kick-filter'])
        assert exc.value.code == 2
