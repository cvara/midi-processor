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

# State tracking
current_cc_original = 0
current_cc_scaled = 0
chick_active = False
active_note_map = {}  # (note, channel) → remapped_note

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

try:
    for msg in inport:
        msg_type = msg.type

        # Handle CC4 on any channel
        if msg_type == 'control_change' and msg.control == HIHAT_CC:
            current_cc_original = msg.value
            scaled = int(min(msg.value * CC_MULTIPLIER, 127))
            current_cc_scaled = scaled

            # Forward scaled CC
            outport.send(mido.Message('control_change', control=HIHAT_CC, value=scaled, channel=HIHAT_OUTPUT_CHANNEL))

            # Generate chick note when crossing threshold
            if scaled >= CHICK_THRESHOLD and not chick_active:
                outport.send(CHICK_ON)
                outport.send(CHICK_OFF)
                chick_active = True
            elif scaled < CHICK_REARM_THRESHOLD:
                chick_active = False

        # Handle hi-hat note_on remapping (any channel)
        elif msg_type == 'note_on':
            note = msg.note
            channel = msg.channel

            # Filter chick notes from DDTi
            if note == CHICK_NOTE:
                continue  # Drop it

            # Splash note - remap to output channel
            if note == SPLASH_NOTE:
                outport.send(mido.Message('note_on', note=note, velocity=msg.velocity, channel=HIHAT_OUTPUT_CHANNEL))
            # Edge notes - remap based on current CC zone
            elif note in ALL_EDGE_NOTES:
                zone = pick_zone(current_cc_original, current_cc_scaled)
                new_note = EDGE_MAP[zone]
                active_note_map[(note, channel)] = new_note
                outport.send(mido.Message('note_on', note=new_note, velocity=msg.velocity, channel=HIHAT_OUTPUT_CHANNEL))
            # Tip notes - remap based on current CC zone
            elif note in ALL_TIP_NOTES:
                zone = pick_zone(current_cc_original, current_cc_scaled)
                new_note = TIP_MAP[zone]
                active_note_map[(note, channel)] = new_note
                outport.send(mido.Message('note_on', note=new_note, velocity=msg.velocity, channel=HIHAT_OUTPUT_CHANNEL))
            else:
                # Non-hihat note - pass through unchanged
                outport.send(msg)

        # Handle note_off with remapping (any channel)
        elif msg_type == 'note_off':
            note = msg.note
            channel = msg.channel

            # Filter chick note_offs from DDTi
            if note == CHICK_NOTE:
                continue

            key = (note, channel)
            remapped_note = active_note_map.pop(key, None)

            if remapped_note is not None:
                outport.send(mido.Message('note_off', note=remapped_note, velocity=msg.velocity, channel=HIHAT_OUTPUT_CHANNEL))
            else:
                outport.send(msg)

        else:
            # Pass everything else through unchanged
            outport.send(msg)

except KeyboardInterrupt:
    pass
finally:
    inport.close()
    outport.close()
