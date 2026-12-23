"""Snare mesh-retrigger filter.

A second snare is dropped when it arrives inside the short window after the
last snare that was actually forwarded and is no louder than that hit. The
captured false trigger was velocity 54 seventeen milliseconds after velocity
61, which is about 88.5% — above the kick filter's 80% cutoff. The snare
default is 100%, so that repeat is dropped. A dropped retrigger does not
refresh the reference, and the note-off that belongs to the dropped note-on
is dropped with it. Time is injected; nothing waits for a later message.
"""

import logging

import mido
import pytest

import midi_processor
from midi_processor import (
    KICK_BOUNCE_VELOCITY_PERCENT,
    MidiProcessor,
    SNARE_DOUBLE_HIT_FILTER_ENABLED,
    SNARE_DOUBLE_HIT_VELOCITY_PERCENT,
    SNARE_DOUBLE_HIT_WINDOW_MS,
    SNARE_NOTES,
    parse_args,
    resolve_snare_filter_enabled,
    snare_filter_enabled_for_cli,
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
    assert SNARE_DOUBLE_HIT_FILTER_ENABLED is True
    assert SNARE_NOTES == frozenset({38})
    assert SNARE_DOUBLE_HIT_WINDOW_MS == 30
    assert SNARE_DOUBLE_HIT_VELOCITY_PERCENT == 100
    # 54/61 is about 88.5%, which the kick cutoff would keep.
    assert 54 * 100 > 61 * KICK_BOUNCE_VELOCITY_PERCENT
    assert 54 * 100 <= 61 * SNARE_DOUBLE_HIT_VELOCITY_PERCENT


def test_default_clock_is_monotonic_and_filter_starts_enabled():
    proc = MidiProcessor()
    assert proc.clock is midi_processor.time.monotonic
    assert proc.snare_filter_enabled is True
    assert proc.kick_filter_enabled is True


def test_constant_is_read_when_the_processor_is_created(monkeypatch, clock):
    monkeypatch.setattr(midi_processor, 'SNARE_DOUBLE_HIT_FILTER_ENABLED', False)
    proc = MidiProcessor(clock=clock)
    quiet = note_on(38, 10)
    assert proc.process(note_on(38, 100))[0].velocity == 100
    clock.advance(0.017)
    assert proc.process(quiet) == [quiet]


class TestRetriggerDecision:
    def test_first_snare_is_forwarded_unchanged(self, proc):
        hit = note_on(38, 1, channel=9, time=4)
        forwarded = proc.process(hit)
        assert forwarded == [hit]
        assert forwarded[0] is hit

    def test_captured_hard_hit_retrigger_is_dropped_on_arrival(self, proc, clock):
        # MIDI Monitor, middle C as C3: channel 10, note D1 is note 38.
        # 14:11:11.630 Note On 10 D1 61, Note Off immediately
        # 14:11:11.647 Note On 10 D1 54, Note Off immediately
        hit = note_on(38, 61, channel=9)
        hit_off = note_off(38, 0, channel=9)
        retrigger = note_on(38, 54, channel=9)
        retrigger_off = note_off(38, 0, channel=9)
        kick = note_on(36, 20, channel=9)
        assert proc.process(hit) == [hit]
        assert proc.process(hit_off) == [hit_off]
        clock.advance(0.017)
        # The retrigger is decided in this call. The next note is not held behind it.
        assert proc.process(retrigger) == []
        assert proc.process(retrigger_off) == []
        assert proc.process(kick) == [kick]

    def test_kick_percent_would_have_kept_the_captured_retrigger(self, proc, clock, monkeypatch):
        monkeypatch.setattr(
            midi_processor, 'SNARE_DOUBLE_HIT_VELOCITY_PERCENT', KICK_BOUNCE_VELOCITY_PERCENT,
        )
        proc.process(note_on(38, 61))
        clock.advance(0.017)
        kept = note_on(38, 54)
        assert proc.process(kept) == [kept]

    def test_equal_and_quieter_repeats_inside_the_window_are_dropped(self, proc, clock):
        proc.process(note_on(38, 61))
        clock.advance(0.017)
        assert proc.process(note_on(38, 61)) == []
        clock.advance(0.005)
        assert proc.process(note_on(38, 54)) == []

    def test_louder_repeat_inside_the_window_is_kept(self, proc, clock):
        proc.process(note_on(38, 61))
        clock.advance(0.017)
        louder = note_on(38, 62)
        assert proc.process(louder) == [louder]

    def test_percent_above_100_drops_a_slightly_louder_retrigger(self, proc, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'SNARE_DOUBLE_HIT_VELOCITY_PERCENT', 110)
        proc.process(note_on(38, 61))
        clock.advance(0.017)
        # 67 is just under 110% of 61; 68 is above it.
        assert proc.process(note_on(38, 67)) == []
        kept = note_on(38, 68)
        # The dropped hit did not become the reference, so 68 is judged against 61.
        assert proc.process(kept) == [kept]

    def test_exact_window_and_velocity_boundaries(self, proc, clock):
        assert proc.process(note_on(38, 100))[0].velocity == 100
        clock.advance(SNARE_DOUBLE_HIT_WINDOW_MS / 1000.0)
        assert proc.process(note_on(38, 100)) == []
        clock.advance(0.001)  # one millisecond past the window
        kept = note_on(38, 1)
        assert proc.process(kept) == [kept]

    def test_one_step_outside_each_boundary_is_kept(self, clock):
        at_velocity = MidiProcessor(clock=clock)
        at_velocity.process(note_on(38, 100))
        clock.advance(0.017)
        louder = note_on(38, 101)
        assert at_velocity.process(louder) == [louder]

        past_window = MidiProcessor(clock=FakeClock())
        past_window.process(note_on(38, 100))
        past_window.clock.advance(SNARE_DOUBLE_HIT_WINDOW_MS / 1000.0 + 0.001)
        quiet = note_on(38, 40)
        assert past_window.process(quiet) == [quiet]

    def test_a_real_stroke_outside_the_window_is_kept_and_becomes_the_reference(self, proc, clock):
        first = note_on(38, 100, channel=9)
        second = note_on(38, 90, channel=9)
        retrigger = note_on(38, 80, channel=9)
        assert proc.process(first) == [first]
        clock.advance(0.040)
        assert proc.process(second) == [second]
        clock.advance(0.017)
        assert proc.process(retrigger) == []
        off_first = note_off(38, channel=9)
        off_second = note_off(38, channel=9)
        off_retrigger = note_off(38, channel=9)
        assert proc.process(off_first) == [off_first]
        assert proc.process(off_second) == [off_second]
        assert proc.process(off_retrigger) == []

    def test_dropped_retrigger_does_not_reset_the_reference(self, proc, clock):
        hit = note_on(38, 100, channel=9)
        retrigger = note_on(38, 54, channel=9)
        later = note_on(38, 20, channel=9)
        assert proc.process(hit) == [hit]
        clock.advance(0.017)
        assert proc.process(retrigger) == []
        clock.advance(SNARE_DOUBLE_HIT_WINDOW_MS / 1000.0)
        assert proc.process(later) == [later]

    def test_quiet_hit_outside_the_window_is_a_new_reference(self, proc, clock):
        proc.process(note_on(38, 40))
        clock.advance(SNARE_DOUBLE_HIT_WINDOW_MS / 1000.0 + 0.005)
        second = note_on(38, 20)
        assert proc.process(second) == [second]
        clock.advance(0.010)
        assert proc.process(note_on(38, 10)) == []


class TestNoteOffPairing:
    def test_note_off_before_the_retrigger_is_forwarded_and_retrigger_off_is_dropped(
        self, proc, clock,
    ):
        hit = note_on(38, 61, channel=9)
        hit_off = note_off(38, 0, channel=9)
        retrigger = note_on(38, 54, channel=9)
        retrigger_off = note_off(38, 0, channel=9)
        assert proc.process(hit) == [hit]
        assert proc.process(hit_off) == [hit_off]
        clock.advance(0.017)
        assert proc.process(retrigger) == []
        assert proc.process(retrigger_off) == []

    def test_long_gate_note_offs_stay_paired_in_order(self, proc, clock):
        hit = note_on(38, 61, channel=9)
        retrigger = note_on(38, 54, channel=9)
        hit_off = note_off(38, 0, channel=9)
        retrigger_off = note_off(38, 0, channel=9)
        assert proc.process(hit) == [hit]
        clock.advance(0.017)
        assert proc.process(retrigger) == []
        assert proc.process(hit_off) == [hit_off]
        assert proc.process(retrigger_off) == []

    def test_velocity_zero_note_on_pairs_as_a_note_off(self, proc, clock):
        proc.process(note_on(38, 100, channel=9))
        clock.advance(0.017)
        assert proc.process(note_on(38, 54, channel=9)) == []
        release = note_on(38, 0, channel=9)
        assert proc.process(release) == [release]
        assert proc.process(note_off(38, channel=9)) == []

    def test_unmatched_note_off_is_forwarded(self, proc):
        stray = note_off(38, 0, channel=9)
        assert proc.process(stray) == [stray]
        proc.process(note_on(38, 80))
        off = note_off(38)
        assert proc.process(off) == [off]
        extra = note_off(38)
        assert proc.process(extra) == [extra]

    def test_velocity_zero_note_on_with_no_history_is_forwarded(self, proc):
        msg = note_on(38, 0, channel=2)
        assert proc.process(msg) == [msg]


class TestScope:
    def test_other_notes_are_not_filtered(self, proc, clock):
        proc.process(note_on(38, 120))
        clock.advance(0.017)
        for note in (40, 42, 46, 48):
            msg = note_on(note, 10, channel=9)
            assert proc.process(msg) == [msg]

    def test_notes_and_channels_are_independent(self, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'SNARE_NOTES', frozenset({38, 40}))
        proc = MidiProcessor(clock=clock)
        assert proc.process(note_on(38, 100, channel=9))[0].note == 38
        other_note = note_on(40, 15, channel=9)
        other_channel = note_on(38, 15, channel=0)
        assert proc.process(other_note) == [other_note]
        assert proc.process(other_channel) == [other_channel]
        assert proc.process(note_on(38, 15, channel=9)) == []

    def test_configured_note_is_filtered(self, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'SNARE_NOTES', frozenset({40}))
        proc = MidiProcessor(clock=clock)
        proc.process(note_on(40, 100))
        clock.advance(0.017)
        assert proc.process(note_on(40, 54)) == []
        # 38 is not in this set, even when it looks like a retrigger.
        plain = note_on(38, 100)
        quiet = note_on(38, 54)
        assert proc.process(plain) == [plain]
        assert proc.process(quiet) == [quiet]

    def test_window_and_percent_constants_are_read_live(self, proc, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'SNARE_DOUBLE_HIT_WINDOW_MS', 20)
        monkeypatch.setattr(midi_processor, 'SNARE_DOUBLE_HIT_VELOCITY_PERCENT', 100)
        proc.process(note_on(38, 100))
        clock.advance(0.020)
        assert proc.process(note_on(38, 100)) == []
        clock.advance(0.001)
        kept = note_on(38, 10)
        assert proc.process(kept) == [kept]

    def test_kick_and_snare_filters_toggle_independently(self, clock):
        kick_only = MidiProcessor(
            clock=clock, kick_filter_enabled=True, snare_filter_enabled=False,
        )
        snare_only = MidiProcessor(
            clock=FakeClock(), kick_filter_enabled=False, snare_filter_enabled=True,
        )
        kick_hit = note_on(36, 100, channel=9)
        kick_bounce = note_on(36, 40, channel=9)
        snare_hit = note_on(38, 61, channel=9)
        snare_retrigger = note_on(38, 54, channel=9)

        assert kick_only.process(kick_hit) == [kick_hit]
        clock.advance(0.017)
        assert kick_only.process(kick_bounce) == []
        assert kick_only.process(snare_hit) == [snare_hit]
        clock.advance(0.017)
        assert kick_only.process(snare_retrigger) == [snare_retrigger]

        assert snare_only.process(kick_hit) == [kick_hit]
        snare_only.clock.advance(0.017)
        assert snare_only.process(kick_bounce) == [kick_bounce]
        assert snare_only.process(snare_hit) == [snare_hit]
        snare_only.clock.advance(0.017)
        assert snare_only.process(snare_retrigger) == []

    def test_hihat_splash_and_chick_win_over_the_snare_set(self, proc, clock, monkeypatch):
        monkeypatch.setattr(midi_processor, 'SNARE_NOTES', frozenset({21, 23, 38, 62}))
        proc.process(cc(0))
        assert proc.process(note_on(21, 10, channel=0)) == []
        splash = proc.process(note_on(23, 10, channel=4))
        assert splash[0].note == 23 and splash[0].channel == 9
        first = proc.process(note_on(62, 100, channel=0))
        clock.advance(0.017)
        second = proc.process(note_on(62, 10, channel=0))
        assert first[0].note == 60 and second[0].note == 60
        assert second[0].velocity == 10

    def test_clock_is_read_only_for_a_real_snare_note_on(self):
        reads = []

        def clock():
            reads.append(1)
            return 0.0

        proc = MidiProcessor(clock=clock, kick_filter_enabled=False)
        proc.process(cc(10))
        proc.process(note_on(36, 10))
        proc.process(note_off(38))
        proc.process(note_on(38, 0))
        assert reads == []
        proc.process(note_on(38, 100))
        assert reads == [1]

    def test_disabled_filter_does_not_read_the_clock_or_drop_anything(self):
        def boom():
            raise AssertionError('clock should not be read when the filter is off')

        proc = MidiProcessor(
            clock=boom, kick_filter_enabled=False, snare_filter_enabled=False,
        )
        hit = note_on(38, 61, channel=9)
        retrigger = note_on(38, 54, channel=9)
        hit_off = note_off(38, channel=9)
        retrigger_off = note_off(38, channel=9)
        assert proc.process(hit) == [hit]
        assert proc.process(retrigger) == [retrigger]
        assert proc.process(hit_off) == [hit_off]
        assert proc.process(retrigger_off) == [retrigger_off]


class TestLogging:
    def test_only_dropped_hits_are_logged_at_debug(self, proc, clock, caplog):
        caplog.set_level(logging.DEBUG, logger='midi_processor')
        proc.process(note_on(38, 61, channel=9))
        clock.advance(0.017)
        assert proc.process(note_on(38, 54, channel=9)) == []
        assert 'dropped snare note=38 ch=9 vel=54 prev_vel=61 dt_ms=17.0' in caplog.text
        caplog.clear()
        clock.advance(SNARE_DOUBLE_HIT_WINDOW_MS / 1000.0)
        proc.process(note_on(38, 10, channel=9))
        assert caplog.text == ''


class TestSwitch:
    @pytest.mark.parametrize('raw', ['0', 'false', 'FALSE', 'no', 'off', ' Off '])
    def test_env_disables(self, raw):
        assert resolve_snare_filter_enabled({'SNARE_DOUBLE_HIT_FILTER': raw}) is False

    @pytest.mark.parametrize('raw', ['1', 'true', 'yes', 'on', ' YES '])
    def test_env_enables(self, raw, monkeypatch):
        monkeypatch.setattr(midi_processor, 'SNARE_DOUBLE_HIT_FILTER_ENABLED', False)
        assert resolve_snare_filter_enabled({'SNARE_DOUBLE_HIT_FILTER': raw}) is True

    def test_missing_or_unknown_env_uses_the_constant(self, monkeypatch):
        assert resolve_snare_filter_enabled({}) is True
        assert resolve_snare_filter_enabled({'SNARE_DOUBLE_HIT_FILTER': ''}) is True
        assert resolve_snare_filter_enabled({'SNARE_DOUBLE_HIT_FILTER': 'maybe'}) is True
        monkeypatch.setattr(midi_processor, 'SNARE_DOUBLE_HIT_FILTER_ENABLED', False)
        assert resolve_snare_filter_enabled({}) is False
        assert resolve_snare_filter_enabled({'SNARE_DOUBLE_HIT_FILTER': 'maybe'}) is False

    def test_cli_overrides_env(self):
        disabled = parse_args(['--no-snare-filter'])
        enabled = parse_args(['--snare-filter'])
        default = parse_args([])
        both = parse_args(['--no-kick-filter', '--snare-filter'])
        assert snare_filter_enabled_for_cli(
            disabled, {'SNARE_DOUBLE_HIT_FILTER': '1'},
        ) is False
        assert snare_filter_enabled_for_cli(
            enabled, {'SNARE_DOUBLE_HIT_FILTER': '0'},
        ) is True
        assert snare_filter_enabled_for_cli(default, {}) is True
        assert both.no_kick_filter is True
        assert both.snare_filter is True
        assert parse_args(['--debug']).debug is True

    def test_both_cli_flags_are_rejected(self):
        with pytest.raises(SystemExit) as exc:
            parse_args(['--snare-filter', '--no-snare-filter'])
        assert exc.value.code == 2

    def test_snare_env_does_not_change_the_kick_switch(self):
        from midi_processor import kick_filter_enabled_for_cli, resolve_kick_filter_enabled

        assert resolve_kick_filter_enabled({'SNARE_DOUBLE_HIT_FILTER': '0'}) is True
        args = parse_args(['--no-snare-filter'])
        assert kick_filter_enabled_for_cli(args, {}) is True
        assert snare_filter_enabled_for_cli(args, {}) is False
