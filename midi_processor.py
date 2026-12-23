import argparse
import logging
import os
import sys
import time
from collections import deque

import mido

logger = logging.getLogger(__name__)

# Hi-hat configuration
CC_MULTIPLIER = 2
CHICK_THRESHOLD = 120      # scaled CC value to trigger chick
CHICK_REARM_THRESHOLD = 50 # scaled CC value to allow next chick (pedal must be released)
HIHAT_OUTPUT_CHANNEL = 9   # All remapped hi-hat notes output to this channel
HIHAT_CC = 4               # CC4 - Foot Control
TIGHT_THRESHOLD = 120      # original CC threshold for tight articulation

# Kick double-hit (beater bounce) filter.
# Drop a kick note-on that arrives within the window after the last *accepted*
# kick on the same note and channel, and whose velocity is at or below
# KICK_BOUNCE_VELOCITY_PERCENT of that hit. A dropped bounce does not become
# the new reference. The decision is the last accepted time and velocity only,
# made when the note-on arrives, so notes are never delayed. The note-off that
# pairs with a dropped note-on is dropped too.
# This file does not otherwise name a kick note. 36 is GM Bass Drum 1 (what
# EZdrummer plays as the main kick). DDTi factory presets send the kick as 35.
# MIDI Monitor shows that note as B0 when middle C is C3.
KICK_DOUBLE_HIT_FILTER_ENABLED = True
KICK_NOTES = frozenset({35, 36})
KICK_DOUBLE_HIT_WINDOW_MS = 240          # longer than the DDTi's 127 ms mask
KICK_BOUNCE_VELOCITY_PERCENT = 80        # drop at or below this percent of the accepted hit

# Snare double-hit (mesh retrigger) filter.
# Same decision as the kick filter: drop a snare note-on that arrives within
# the window after the last *accepted* snare on the same note and channel,
# when its velocity is at or below SNARE_DOUBLE_HIT_VELOCITY_PERCENT of that
# hit. A dropped retrigger does not become the new reference. The decision
# uses only that hit's time and velocity, so notes are never delayed. The
# note-off that pairs with a dropped note-on is dropped too.
# 38 is GM Acoustic Snare. MIDI Monitor shows it as D1 when middle C is C3.
# A captured hard hit on this kit sent 61, then 54 seventeen milliseconds
# later (about 88.5%). The kick filter's 80% cutoff would keep that second
# hit, so the snare default is 100%: drop a repeat that is as loud as the
# accepted hit or quieter. A louder second hit inside the window is kept.
# Raise the percent above 100 to also drop a slightly louder retrigger.
# 30 ms is long enough for the 17 ms capture and short enough that ordinary
# snare strokes and rolls stay outside the window.
SNARE_DOUBLE_HIT_FILTER_ENABLED = True
SNARE_NOTES = frozenset({38})
SNARE_DOUBLE_HIT_WINDOW_MS = 30
SNARE_DOUBLE_HIT_VELOCITY_PERCENT = 100  # drop at or below this percent of the accepted hit

_FILTER_FALSE = frozenset({'0', 'false', 'no', 'off'})
_FILTER_TRUE = frozenset({'1', 'true', 'yes', 'on'})

# Special notes
CHICK_NOTE = 21    # Pedal chick - we'll generate our own, drop DDTi's
SPLASH_NOTE = 23   # Pedal splash - pass through

# All articulations (edge_note, tip_note) per zone, tight → fully open
# Zone 7 (open 7) is kept here for reference but excluded from active zones
ARTICULATIONS = (
    (62,  63),  # zone 0 – tight
    (22,  61),  # zone 1 – open 1
    (64,  12),  # zone 2 – open 2
    (24,  13),  # zone 3 – open 3
    (25,  14),  # zone 4 – open 4
    (26,  15),  # zone 5 – open 5
    (60,  16),  # zone 6 – open 6
    (124, 17),  # zone 7 – open 7 / fully open (inactive)
)

# Active articulations: drop zone 7 so remaining zones are wider and easier to trigger
ACTIVE_ARTICULATIONS = ARTICULATIONS[:-1]

# EZdrummer note mapping (zone index → note number) - tuples are faster than lists
EDGE_MAP = tuple(a[0] for a in ACTIVE_ARTICULATIONS)  # zones 0-6: tight → open 6
TIP_MAP  = tuple(a[1] for a in ACTIVE_ARTICULATIONS)  # zones 0-6: tight → open 6

# Detection sets (all known articulations, including inactive zone 7)
ALL_EDGE_NOTES = frozenset({a[0] for a in ARTICULATIONS} | {7})
ALL_TIP_NOTES  = frozenset({a[1] for a in ARTICULATIONS} | {8})

# Pre-create chick messages (immutable, can be reused)
CHICK_ON = mido.Message('note_on', note=CHICK_NOTE, velocity=127, channel=HIHAT_OUTPUT_CHANNEL)
CHICK_OFF = mido.Message('note_off', note=CHICK_NOTE, velocity=0, channel=HIHAT_OUTPUT_CHANNEL)


def pick_zone(original_cc, scaled_cc):
    """Map CC to 7 zones. Zone 0 = tight (original CC > 120), zone 6 = fully open (scaled CC == 0), zones 1-5 spread evenly across scaled CC 1-127."""
    if original_cc > TIGHT_THRESHOLD:
        return 0
    if scaled_cc == 0:
        return 6
    # Zones 1-5 across scaled_cc 1-127 (~25 values each)
    return 5 - min((scaled_cc - 1) // 25, 4)


class MidiProcessor:
    """Pure MIDI processing, separate from port I/O.

    Pedal state starts fully open (CC 0) and chick is disarmed, matching the
    previous module-level defaults. Each instance keeps its own state.

    ``clock`` returns seconds from a monotonic source (time.monotonic by
    default) and exists so tests can step time. It is only read for kick
    note-ons while the bounce filter is enabled, and for snare note-ons
    while the snare double-hit filter is enabled.
    """

    def __init__(self, clock=None, kick_filter_enabled=None, snare_filter_enabled=None):
        self.current_cc_original = 0
        self.current_cc_scaled = 0
        self.chick_active = False
        self.active_note_map = {}  # (note, channel) → remapped_note
        self.clock = time.monotonic if clock is None else clock
        if kick_filter_enabled is None:
            kick_filter_enabled = KICK_DOUBLE_HIT_FILTER_ENABLED
        self.kick_filter_enabled = kick_filter_enabled
        if snare_filter_enabled is None:
            snare_filter_enabled = SNARE_DOUBLE_HIT_FILTER_ENABLED
        self.snare_filter_enabled = snare_filter_enabled
        # (note, channel) → (seconds, velocity) of the last hit we forwarded
        self._last_accepted_kick = {}
        self._last_accepted_snare = {}
        # (note, channel) → deque of booleans; True forwards that note's note-off
        self._pending_kick_offs = {}
        self._pending_snare_offs = {}

    def process(self, msg):
        """Return MIDI messages to forward, in send order.

        An empty list means the input was dropped. Messages that pass through
        unchanged are the same objects that arrived. Nothing is buffered:
        the result is decided from this message and the current state.
        """
        msg_type = msg.type

        # Handle CC4 on any channel
        if msg_type == 'control_change' and msg.control == HIHAT_CC:
            self.current_cc_original = msg.value
            scaled = int(min(msg.value * CC_MULTIPLIER, 127))
            self.current_cc_scaled = scaled

            # Forward scaled CC
            out = [mido.Message(
                'control_change',
                control=HIHAT_CC,
                value=scaled,
                channel=HIHAT_OUTPUT_CHANNEL,
            )]

            # Generate chick note when crossing threshold
            if scaled >= CHICK_THRESHOLD and not self.chick_active:
                out.append(CHICK_ON)
                out.append(CHICK_OFF)
                self.chick_active = True
            elif scaled < CHICK_REARM_THRESHOLD:
                self.chick_active = False

            return out

        # Handle hi-hat note_on remapping (any channel)
        if msg_type == 'note_on':
            note = msg.note
            channel = msg.channel

            # Filter chick notes from DDTi
            if note == CHICK_NOTE:
                return []

            # Splash note - remap to output channel
            if note == SPLASH_NOTE:
                return [mido.Message(
                    'note_on',
                    note=note,
                    velocity=msg.velocity,
                    channel=HIHAT_OUTPUT_CHANNEL,
                )]

            # Edge notes - remap based on current CC zone
            if note in ALL_EDGE_NOTES:
                zone = pick_zone(self.current_cc_original, self.current_cc_scaled)
                new_note = EDGE_MAP[zone]
                self.active_note_map[(note, channel)] = new_note
                return [mido.Message(
                    'note_on',
                    note=new_note,
                    velocity=msg.velocity,
                    channel=HIHAT_OUTPUT_CHANNEL,
                )]

            # Tip notes - remap based on current CC zone
            if note in ALL_TIP_NOTES:
                zone = pick_zone(self.current_cc_original, self.current_cc_scaled)
                new_note = TIP_MAP[zone]
                self.active_note_map[(note, channel)] = new_note
                return [mido.Message(
                    'note_on',
                    note=new_note,
                    velocity=msg.velocity,
                    channel=HIHAT_OUTPUT_CHANNEL,
                )]

            # Kick bounce filter, then snare retrigger filter, then any other note
            if self.kick_filter_enabled and note in KICK_NOTES:
                return self._filter_double_hit_note_on(
                    msg,
                    self._last_accepted_kick,
                    self._pending_kick_offs,
                    KICK_DOUBLE_HIT_WINDOW_MS,
                    KICK_BOUNCE_VELOCITY_PERCENT,
                    'kick',
                )

            if self.snare_filter_enabled and note in SNARE_NOTES:
                return self._filter_double_hit_note_on(
                    msg,
                    self._last_accepted_snare,
                    self._pending_snare_offs,
                    SNARE_DOUBLE_HIT_WINDOW_MS,
                    SNARE_DOUBLE_HIT_VELOCITY_PERCENT,
                    'snare',
                )

            return [msg]

        # Handle note_off with remapping (any channel)
        if msg_type == 'note_off':
            note = msg.note
            channel = msg.channel

            # Filter chick note_offs from DDTi
            if note == CHICK_NOTE:
                return []

            remapped_note = self.active_note_map.pop((note, channel), None)
            if remapped_note is not None:
                return [mido.Message(
                    'note_off',
                    note=remapped_note,
                    velocity=msg.velocity,
                    channel=HIHAT_OUTPUT_CHANNEL,
                )]

            if self.kick_filter_enabled and note in KICK_NOTES:
                return self._filter_double_hit_note_off(msg, self._pending_kick_offs)

            if self.snare_filter_enabled and note in SNARE_NOTES:
                return self._filter_double_hit_note_off(msg, self._pending_snare_offs)

            return [msg]

        # Pass everything else through unchanged
        return [msg]

    def _filter_double_hit_note_on(
        self, msg, last_accepted, pending_offs, window_ms, velocity_percent, label,
    ):
        # DDTi sends note-off as its own message (velocity 0). A note-on with
        # velocity 0 is the same event in the MIDI spec, so pair it here
        # instead of treating it as a new hit.
        if msg.velocity == 0:
            return self._filter_double_hit_note_off(msg, pending_offs)

        now = self.clock()
        note = msg.note
        channel = msg.channel
        velocity = msg.velocity
        key = (note, channel)
        last = last_accepted.get(key)

        if last is not None:
            last_time, last_velocity = last
            dt_ms = (now - last_time) * 1000.0
            if (
                dt_ms <= window_ms
                and velocity * 100 <= last_velocity * velocity_percent
            ):
                self._push_pending_note_off(pending_offs, key, forward=False)
                logger.debug(
                    'dropped %s note=%s ch=%s vel=%s prev_vel=%s dt_ms=%.1f',
                    label, note, channel, velocity, last_velocity, dt_ms,
                )
                return []

        last_accepted[key] = (now, velocity)
        self._push_pending_note_off(pending_offs, key, forward=True)
        return [msg]

    def _filter_double_hit_note_off(self, msg, pending_offs):
        key = (msg.note, msg.channel)
        queue = pending_offs.get(key)
        if not queue:
            return [msg]
        forward = queue.popleft()
        if not queue:
            del pending_offs[key]
        if forward:
            return [msg]
        return []

    def _push_pending_note_off(self, pending_offs, key, forward):
        queue = pending_offs.get(key)
        if queue is None:
            queue = deque()
            pending_offs[key] = queue
        queue.append(forward)


def _resolve_filter_enabled(env_name, default, environ=None):
    """Constant by default. The named environment variable overrides it when set.

    Accepted values are 0/false/no/off and 1/true/yes/on. Anything else leaves
    the constant in place.
    """
    if environ is None:
        environ = os.environ
    raw = environ.get(env_name)
    if raw is None or raw.strip() == '':
        return default
    value = raw.strip().lower()
    if value in _FILTER_FALSE:
        return False
    if value in _FILTER_TRUE:
        return True
    return default


def resolve_kick_filter_enabled(environ=None):
    """Constant by default. KICK_DOUBLE_HIT_FILTER overrides it when set.

    Accepted values are 0/false/no/off and 1/true/yes/on. Anything else leaves
    the constant in place.
    """
    return _resolve_filter_enabled(
        'KICK_DOUBLE_HIT_FILTER', KICK_DOUBLE_HIT_FILTER_ENABLED, environ,
    )


def resolve_snare_filter_enabled(environ=None):
    """Constant by default. SNARE_DOUBLE_HIT_FILTER overrides it when set.

    Accepted values are 0/false/no/off and 1/true/yes/on. Anything else leaves
    the constant in place.
    """
    return _resolve_filter_enabled(
        'SNARE_DOUBLE_HIT_FILTER', SNARE_DOUBLE_HIT_FILTER_ENABLED, environ,
    )


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='Real-time MIDI processor for a DDTi trigger module.',
    )
    kick_group = parser.add_mutually_exclusive_group()
    kick_group.add_argument(
        '--kick-filter',
        action='store_true',
        help='Enable the kick double-hit filter (overrides KICK_DOUBLE_HIT_FILTER=0)',
    )
    kick_group.add_argument(
        '--no-kick-filter',
        action='store_true',
        help='Disable the kick double-hit filter',
    )
    snare_group = parser.add_mutually_exclusive_group()
    snare_group.add_argument(
        '--snare-filter',
        action='store_true',
        help='Enable the snare double-hit filter (overrides SNARE_DOUBLE_HIT_FILTER=0)',
    )
    snare_group.add_argument(
        '--no-snare-filter',
        action='store_true',
        help='Disable the snare double-hit filter',
    )
    parser.add_argument(
        '--debug',
        action='store_true',
        help='Log dropped kick and snare hits at debug level',
    )
    return parser.parse_args(argv)


def kick_filter_enabled_for_cli(args, environ=None):
    if args.no_kick_filter:
        return False
    if args.kick_filter:
        return True
    return resolve_kick_filter_enabled(environ=environ)


def snare_filter_enabled_for_cli(args, environ=None):
    if args.no_snare_filter:
        return False
    if args.snare_filter:
        return True
    return resolve_snare_filter_enabled(environ=environ)


def open_ports():
    try:
        inport = mido.open_input('DDTi')
    except OSError:
        try:
            inport = mido.open_input()
        except Exception:
            sys.exit(1)

    try:
        outport = mido.open_output('IAC Driver Bus 1')
    except OSError:
        inport.close()
        sys.exit(1)

    return inport, outport


def run_loop(processor, inport, outport):
    try:
        for msg in inport:
            for out_msg in processor.process(msg):
                outport.send(out_msg)
    except KeyboardInterrupt:
        pass
    finally:
        inport.close()
        outport.close()


def main(argv=None):
    args = parse_args(argv)
    if args.debug:
        logging.basicConfig(
            level=logging.DEBUG,
            format='%(levelname)s %(name)s: %(message)s',
        )
    processor = MidiProcessor(
        kick_filter_enabled=kick_filter_enabled_for_cli(args),
        snare_filter_enabled=snare_filter_enabled_for_cli(args),
    )
    inport, outport = open_ports()
    run_loop(processor, inport, outport)


if __name__ == '__main__':
    main()
