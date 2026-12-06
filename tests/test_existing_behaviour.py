"""Characterization tests for the hi-hat processor as it behaved before the kick filter.

Pedal zones, chick generation, and pass-through are locked to the current
rules. Numbers here are the musical behaviour, not a copy of the implementation.
"""

import importlib

import mido
import pytest

import midi_processor
from midi_processor import (
    ACTIVE_ARTICULATIONS,
    ALL_EDGE_NOTES,
    ALL_TIP_NOTES,
    ARTICULATIONS,
    CC_MULTIPLIER,
    CHICK_NOTE,
    CHICK_REARM_THRESHOLD,
    CHICK_THRESHOLD,
    EDGE_MAP,
    HIHAT_CC,
    HIHAT_OUTPUT_CHANNEL,
    MidiProcessor,
    SPLASH_NOTE,
    TIGHT_THRESHOLD,
    TIP_MAP,
    pick_zone,
)


EDGE_OUT = (62, 22, 64, 24, 25, 26, 60)  # zones 0-6
TIP_OUT = (63, 61, 12, 13, 14, 15, 16)
EDGE_INPUTS = (62, 22, 64, 24, 25, 26, 60, 124, 7)
TIP_INPUTS = (63, 61, 12, 13, 14, 15, 16, 17, 8)

# Inclusive raw-CC ranges. Zone 0 is the tight pedal, zone 6 is fully open.
PEDAL_ZONES = (
    (0, 0, 6),
    (1, 12, 5),
    (13, 25, 4),
    (26, 37, 3),
    (38, 50, 2),
    (51, 120, 1),
    (121, 127, 0),
)


def cc(value, channel=0, control=HIHAT_CC, time=0):
    return mido.Message(
        'control_change', channel=channel, control=control, value=value, time=time,
    )


def note_on(note, velocity=100, channel=0, time=0):
    return mido.Message(
        'note_on', channel=channel, note=note, velocity=velocity, time=time,
    )


def note_off(note, velocity=0, channel=0, time=0):
    return mido.Message(
        'note_off', channel=channel, note=note, velocity=velocity, time=time,
    )


@pytest.fixture
def proc():
    return MidiProcessor()


def test_documented_defaults():
    assert CC_MULTIPLIER == 2
    assert CHICK_THRESHOLD == 120
    assert CHICK_REARM_THRESHOLD == 50
    assert HIHAT_OUTPUT_CHANNEL == 9
    assert HIHAT_CC == 4
    assert TIGHT_THRESHOLD == 120
    assert CHICK_NOTE == 21
    assert SPLASH_NOTE == 23


def test_articulation_maps_and_inactive_open_zone():
    assert ARTICULATIONS == (
        (62, 63),
        (22, 61),
        (64, 12),
        (24, 13),
        (25, 14),
        (26, 15),
        (60, 16),
        (124, 17),
    )
    assert ACTIVE_ARTICULATIONS == ARTICULATIONS[:-1]
    assert EDGE_MAP == EDGE_OUT
    assert TIP_MAP == TIP_OUT
    assert len(EDGE_MAP) == 7
    assert len(TIP_MAP) == 7
    # Zone 7 is recognized on input and is not an output zone.
    assert 124 in ALL_EDGE_NOTES and 124 not in EDGE_MAP
    assert 17 in ALL_TIP_NOTES and 17 not in TIP_MAP
    # Extra edge/tip inputs the DDTi path is detected on.
    assert 7 in ALL_EDGE_NOTES and 7 not in EDGE_MAP
    assert 8 in ALL_TIP_NOTES and 8 not in TIP_MAP
    assert ALL_EDGE_NOTES == frozenset(EDGE_INPUTS)
    assert ALL_TIP_NOTES == frozenset(TIP_INPUTS)
    assert ALL_EDGE_NOTES.isdisjoint(ALL_TIP_NOTES)
    assert CHICK_NOTE not in ALL_EDGE_NOTES | ALL_TIP_NOTES
    assert SPLASH_NOTE not in ALL_EDGE_NOTES | ALL_TIP_NOTES


def test_import_does_not_open_midi_ports(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError('MIDI port opened during import')

    monkeypatch.setattr(mido, 'open_input', boom)
    monkeypatch.setattr(mido, 'open_output', boom)
    importlib.reload(midi_processor)


class TestPickZone:
    @pytest.mark.parametrize('original,scaled,zone', [
        (0, 0, 6),
        (120, 0, 6),       # tight is strictly above 120; scaled 0 stays open
        (121, 0, 0),       # tight wins even if scaled CC looks fully open
        (127, 0, 0),
        (121, 127, 0),
        (100, 1, 5),
        (100, 25, 5),
        (100, 26, 4),
        (100, 50, 4),
        (100, 51, 3),
        (100, 75, 3),
        (100, 76, 2),
        (100, 100, 2),
        (100, 101, 1),
        (100, 127, 1),
        (120, 127, 1),     # raw 120 is not tight; capped scaled CC is zone 1
        (0, 127, 1),
    ])
    def test_boundaries(self, original, scaled, zone):
        assert pick_zone(original, scaled) == zone

    def test_scaled_ranges_when_pedal_is_not_tight(self):
        ranges = (
            (0, 0, 6),
            (1, 25, 5),
            (26, 50, 4),
            (51, 75, 3),
            (76, 100, 2),
            (101, 127, 1),
        )
        for start, end, zone in ranges:
            for scaled in range(start, end + 1):
                assert pick_zone(50, scaled) == zone

    def test_result_stays_inside_active_zones(self):
        for original in range(128):
            for scaled in range(128):
                assert 0 <= pick_zone(original, scaled) <= 6


class TestPedalCc:
    @pytest.mark.parametrize('raw,scaled', [
        (0, 0),
        (1, 2),
        (12, 24),
        (13, 26),
        (25, 50),
        (50, 100),
        (59, 118),
        (60, 120),
        (63, 126),
        (64, 127),
        (120, 127),
        (127, 127),
    ])
    def test_scales_by_multiplier_and_forces_output_channel(self, raw, scaled):
        out = MidiProcessor().process(cc(raw, channel=3, time=4))
        forwarded = out[0]
        assert forwarded.type == 'control_change'
        assert forwarded.control == 4
        assert forwarded.channel == 9
        assert forwarded.value == scaled
        assert forwarded.time == 0
        if scaled >= 120:
            assert len(out) == 3
        else:
            assert len(out) == 1

    def test_non_pedal_cc_passes_through_and_does_not_move_the_zone(self, proc):
        proc.process(cc(127))  # tight
        sustain = cc(0, channel=4, control=64, time=2)
        assert proc.process(sustain) == [sustain]
        assert proc.process(sustain)[0] is sustain
        edge = proc.process(note_on(62, 70, channel=1))
        assert edge[0].note == EDGE_OUT[0]

    def test_every_raw_pedal_value_selects_its_zone(self):
        for start, end, zone in PEDAL_ZONES:
            for raw in range(start, end + 1):
                proc = MidiProcessor()
                forwarded = proc.process(cc(raw, channel=8))
                assert forwarded[0].value == min(raw * 2, 127)
                edge = proc.process(note_on(124, 50, channel=2))
                tip = proc.process(note_on(8, 40, channel=2))
                assert edge[0].note == EDGE_OUT[zone], (raw, edge[0].note)
                assert tip[0].note == TIP_OUT[zone], (raw, tip[0].note)
                assert edge[0].channel == 9 and tip[0].channel == 9
                assert edge[0].velocity == 50 and tip[0].velocity == 40
                assert edge[0].type == 'note_on' and tip[0].type == 'note_on'


class TestChick:
    def test_fires_once_when_scaled_cc_crosses_threshold_and_rearms_below_50(self):
        proc = MidiProcessor()

        below = proc.process(cc(59, channel=1))
        assert [m.type for m in below] == ['control_change']
        assert below[0].value == 118

        crossed = proc.process(cc(60, channel=2, time=9))
        assert len(crossed) == 3
        assert crossed[0].value == 120
        assert crossed[0].channel == 9
        assert crossed[1].type == 'note_on'
        assert crossed[1].note == 21
        assert crossed[1].velocity == 127
        assert crossed[1].channel == 9
        assert crossed[1].time == 0
        assert crossed[2].type == 'note_off'
        assert crossed[2].note == 21
        assert crossed[2].velocity == 0
        assert crossed[2].channel == 9

        held = proc.process(cc(127))
        assert len(held) == 1 and held[0].value == 127

        # Scaled 60 is still above the rearm point.
        mid = proc.process(cc(30))
        assert len(mid) == 1 and mid[0].value == 60

        # Scaled 50 does not rearm. The next press must not chick.
        boundary = proc.process(cc(25))
        assert len(boundary) == 1 and boundary[0].value == 50
        assert len(proc.process(cc(90))) == 1

        rearmed = proc.process(cc(24))
        assert len(rearmed) == 1 and rearmed[0].value == 48
        assert all(m.type == 'control_change' for m in rearmed)

        again = proc.process(cc(100))
        assert len(again) == 3
        assert again[1].note == 21 and again[1].type == 'note_on'
        assert again[2].type == 'note_off' and again[2].note == 21

    def test_closing_the_pedal_does_not_chick(self):
        proc = MidiProcessor()
        proc.process(cc(127))
        for raw in (90, 60, 40, 25, 24, 0):
            out = proc.process(cc(raw))
            assert [m.type for m in out] == ['control_change']
        again = proc.process(cc(61))
        assert len(again) == 3
        assert again[0].value == 122

    def test_jump_from_open_to_closed_chicks_once(self, proc):
        out = proc.process(cc(127))
        assert len(out) == 3
        assert out[0].value == 127
        assert out[1].type == 'note_on' and out[2].type == 'note_off'

    def test_ddti_chick_notes_are_dropped_on_any_channel(self, proc):
        for channel in (0, 9, 15):
            assert proc.process(note_on(21, 127, channel=channel)) == []
            assert proc.process(note_off(21, 0, channel=channel)) == []
            assert proc.process(note_on(21, 1, channel=channel, time=3)) == []


class TestHiHatNotes:
    def test_defaults_to_fully_open_before_any_pedal_cc(self, proc):
        edge = proc.process(note_on(22, 15, channel=0))
        tip = proc.process(note_on(61, 16, channel=0))
        assert edge[0].note == 60
        assert tip[0].note == 16

    @pytest.mark.parametrize('zone,raw', [
        (6, 0), (5, 12), (4, 13), (3, 26), (2, 38), (1, 51), (1, 120), (0, 121), (0, 127),
    ])
    def test_every_edge_and_tip_input_maps_to_the_current_zone(self, zone, raw):
        proc = MidiProcessor()
        proc.process(cc(raw))
        for note in EDGE_INPUTS:
            out = proc.process(note_on(note, 88, channel=5))
            assert out[0].note == EDGE_OUT[zone]
            assert out[0].velocity == 88
            assert out[0].channel == 9
            assert out[0].type == 'note_on'
        for note in TIP_INPUTS:
            out = proc.process(note_on(note, 33, channel=5))
            assert out[0].note == TIP_OUT[zone]
            assert out[0].velocity == 33
            assert out[0].channel == 9

    def test_note_off_uses_the_zone_from_note_on(self):
        proc = MidiProcessor()
        proc.process(cc(0))  # open, edge output 60
        proc.process(note_on(62, 100, channel=4))
        proc.process(cc(127))  # tight, but the held note stays on 60
        off = proc.process(note_off(62, 64, channel=4, time=8))
        assert len(off) == 1
        assert off[0].type == 'note_off'
        assert off[0].note == 60
        assert off[0].velocity == 64
        assert off[0].channel == 9
        assert off[0].time == 0

    def test_channels_are_tracked_separately(self):
        proc = MidiProcessor()
        proc.process(cc(0))
        proc.process(note_on(7, 100, channel=0))  # edge input → 60
        proc.process(cc(127))
        proc.process(note_on(7, 90, channel=3))  # same source note, tight → 62
        off_open = proc.process(note_off(7, 0, channel=0))
        off_tight = proc.process(note_off(7, 10, channel=3))
        assert off_open[0].note == 60 and off_open[0].velocity == 0
        assert off_tight[0].note == 62 and off_tight[0].velocity == 10

    def test_overlapping_edge_and_tip_release_independently(self):
        proc = MidiProcessor()
        proc.process(cc(0))
        proc.process(note_on(62, 100, channel=9))
        proc.process(note_on(63, 90, channel=9))
        assert proc.process(note_off(63, 0, channel=9))[0].note == 16
        assert proc.process(note_off(62, 0, channel=9))[0].note == 60

    def test_retrigger_overwrites_the_stored_note(self):
        proc = MidiProcessor()
        proc.process(cc(0))
        proc.process(note_on(62, 100, channel=0))  # → 60
        proc.process(cc(127))
        proc.process(note_on(62, 110, channel=0))  # same key → 62
        off = proc.process(note_off(62, 0, channel=0))
        assert off[0].note == 62
        stray = note_off(62, 0, channel=0)
        assert proc.process(stray) == [stray]

    def test_note_off_without_a_prior_note_on_passes_through(self, proc):
        stray = note_off(62, 20, channel=6, time=1)
        assert proc.process(stray) == [stray]
        assert proc.process(stray)[0] is stray

    def test_velocity_zero_note_on_is_still_a_note_on(self, proc):
        proc.process(cc(0))
        msg = note_on(62, velocity=0, channel=1)
        out = proc.process(msg)
        assert out[0].type == 'note_on'
        assert out[0].velocity == 0
        assert out[0].note == 60
        assert out[0].channel == 9
        released = proc.process(note_off(62, 0, channel=1))
        assert released[0].type == 'note_off' and released[0].note == 60

    def test_remapping_does_not_mutate_the_input(self, proc):
        msg = note_on(62, 80, channel=2, time=6)
        proc.process(cc(127, time=4))
        proc.process(msg)
        assert msg.note == 62
        assert msg.channel == 2
        assert msg.velocity == 80
        assert msg.time == 6

    def test_splash_note_on_changes_channel_only(self, proc):
        msg = note_on(23, 77, channel=4, time=2)
        out = proc.process(msg)
        assert len(out) == 1
        assert out[0] is not msg
        assert out[0].type == 'note_on'
        assert out[0].note == 23
        assert out[0].velocity == 77
        assert out[0].channel == 9
        assert out[0].time == 0

    def test_splash_note_off_passes_through_on_the_original_channel(self, proc):
        off = note_off(23, 0, channel=4, time=2)
        assert proc.process(off) == [off]
        assert proc.process(off)[0] is off


class TestPassThrough:
    @pytest.mark.parametrize('note', [35, 36, 38, 40, 42, 44, 46, 48, 49, 51, 100])
    def test_non_hihat_notes_keep_note_channel_and_velocity(self, proc, note):
        on = note_on(note, 91, channel=9, time=1)
        off = note_off(note, 0, channel=9, time=2)
        forwarded_on = proc.process(on)
        forwarded_off = proc.process(off)
        assert forwarded_on == [on] and forwarded_on[0] is on
        assert forwarded_off == [off] and forwarded_off[0] is off

    def test_other_message_types_pass_through(self, proc):
        messages = [
            mido.Message('pitchwheel', pitch=1000, channel=0, time=1),
            mido.Message('program_change', program=4, channel=9),
            mido.Message('aftertouch', value=20, channel=9),
            mido.Message('polytouch', note=38, value=20, channel=9),
            mido.Message('sysex', data=(0x7E, 0, 1)),
        ]
        for msg in messages:
            assert proc.process(msg) == [msg]
            assert proc.process(msg)[0] is msg

    def test_processors_do_not_share_pedal_state(self):
        closed = MidiProcessor()
        still_open = MidiProcessor()
        closed.process(cc(127))
        assert closed.process(note_on(62, 10))[0].note == EDGE_OUT[0]
        assert still_open.process(note_on(62, 10))[0].note == EDGE_OUT[6]
        # Chick arms only the processor that saw the pedal.
        assert len(closed.process(cc(127))) == 1
        assert len(still_open.process(cc(127))) == 3
