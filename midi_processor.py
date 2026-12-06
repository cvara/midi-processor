import mido
import sys

# Hi-hat configuration
CC_MULTIPLIER = 2
CHICK_THRESHOLD = 120      # scaled CC value to trigger chick
CHICK_REARM_THRESHOLD = 50 # scaled CC value to allow next chick (pedal must be released)
HIHAT_OUTPUT_CHANNEL = 9   # All remapped hi-hat notes output to this channel
HIHAT_CC = 4               # CC4 - Foot Control
TIGHT_THRESHOLD = 120      # original CC threshold for tight articulation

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
    """

    def __init__(self):
        self.current_cc_original = 0
        self.current_cc_scaled = 0
        self.chick_active = False
        self.active_note_map = {}  # (note, channel) → remapped_note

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

            # Non-hihat note - pass through unchanged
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

            return [msg]

        # Pass everything else through unchanged
        return [msg]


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


def main():
    inport, outport = open_ports()
    run_loop(MidiProcessor(), inport, outport)


if __name__ == '__main__':
    main()
