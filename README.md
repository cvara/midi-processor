# midi-processor

A real-time MIDI processor that does the following:

- Reads from a DDTi input device
- Remaps hi-hat notes to EZdrummer zones based on pedal position (CC4)
- generates pedal chick events
- optionally drops a quiet second kick caused by beater bounce
- forwards everything through an IAC Driver virtual MIDI port

## Requirements

- macOS (uses IAC Driver for virtual MIDI routing)
- Python 3.8+
- [mido](https://mido.readthedocs.io/) library

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/cvara/midi-processor.git ~/projects/midi-processor
cd ~/projects/midi-processor
```

### 2. Create a virtual environment

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Enable the IAC Driver

1. Open **Audio MIDI Setup** (Applications → Utilities → Audio MIDI Setup)
2. Go to **Window → Show MIDI Studio**
3. Double-click **IAC Driver**
4. Check **Device is online**
5. Make sure a port named **Bus 1** exists (add one if it doesn't)

### 5. Run the script

```bash
source venv/bin/activate
python midi_processor.py
```

The script will:

- Connect to the **DDTi** MIDI input (falls back to the default input if not found)
- Output processed MIDI to **IAC Driver Bus 1**
- Run until interrupted with `Ctrl+C`

## Configuration

All tuneable parameters are at the top of `midi_processor.py`:

| Variable                | Default | Description                                      |
| ----------------------- | ------- | ------------------------------------------------ |
| `CC_MULTIPLIER`         | `2`     | Scales raw CC4 pedal value                       |
| `CHICK_THRESHOLD`       | `120`   | Scaled CC value that triggers a pedal chick      |
| `CHICK_REARM_THRESHOLD` | `50`    | Scaled CC value below which chick can re-trigger |
| `HIHAT_OUTPUT_CHANNEL`  | `9`     | MIDI channel for all hi-hat output               |
| `HIHAT_CC`              | `4`     | CC number for foot pedal                         |
| `TIGHT_THRESHOLD`       | `120`   | Raw CC threshold for tight articulation (zone 0) |
| `KICK_DOUBLE_HIT_FILTER_ENABLED` | `True` | Drop quiet kick bounces. `False` turns the filter off |
| `KICK_NOTES`            | `{35, 36}` | Kick note numbers. 35 is the DDTi factory kick; 36 is GM bass drum |
| `KICK_DOUBLE_HIT_WINDOW_MS` | `1000` | How long after an accepted kick a quieter hit counts as a bounce |
| `KICK_BOUNCE_VELOCITY_PERCENT` | `80` | Drop a kick in that window at or below this percent of the accepted hit |

## Kick double-hit filter

A mesh kick with a physical beater can bounce back into the head. That second hit often lands more than 127 ms later, which is the longest mask the DDTi itself can set, so it reaches this processor as another kick.

On each kick note-on the processor looks at the last kick it **accepted** (the same note and channel) and decides immediately:

- within `KICK_DOUBLE_HIT_WINDOW_MS` (1000 ms), and
- velocity at or below `KICK_BOUNCE_VELOCITY_PERCENT` (80%) of that hit

→ the note-on is dropped, and so is the note-off that belongs to it. A real second stroke (outside the window, or louder than 80%) is forwarded and becomes the new reference. A dropped bounce leaves the previous accepted hit in place. The decision uses only that hit's time and velocity, so the note is forwarded or discarded as soon as it arrives.

`KICK_NOTES` defaults to `{35, 36}`. **35** is the DDTi factory kick. MIDI Monitor shows it as **B0** when middle C is C3 (the app's usual setting), on channel 10. **36** is GM Bass Drum 1. Each note is filtered on its own; a bounce on 35 does not affect a hit on 36.

### Turn the filter off

Any one of these is enough:

```bash
python midi_processor.py --no-kick-filter
```

```bash
KICK_DOUBLE_HIT_FILTER=0 python midi_processor.py
```

```python
KICK_DOUBLE_HIT_FILTER_ENABLED = False
```

`KICK_DOUBLE_HIT_FILTER` accepts `0/false/no/off` and `1/true/yes/on`. `--kick-filter` forces it back on when the environment variable has turned it off.

### Tune it

Run with debug logging and play a few bounces, then a real double:

```bash
python midi_processor.py --debug
```

Each dropped hit is logged with its note, channel, velocity, the previous accepted velocity, and how many milliseconds separated them.

- Bounces still get through: raise `KICK_DOUBLE_HIT_WINDOW_MS` or `KICK_BOUNCE_VELOCITY_PERCENT`. A captured DDTi bounce was velocity 31 about 150 ms after velocity 44 (roughly 70%), which is why the percent default is 80.
- Real doubles are disappearing: lower one of those. A normal double is about as loud as the first hit, so it stays above 80% and is kept. A softer real kick inside the 1000 ms window is dropped too.

Restart the script after editing the constants.

## Note mapping

Hi-hat notes are mapped to one of 7 open/close zones depending on pedal position. Zones 0 (tight) through 6 (fully open) each correspond to a distinct EZdrummer note for both edge and tip articulations. The eighth EZdrummer articulation (open 7, edge 124 / tip 17) is still recognized on input, but it is not an output zone, so the remaining zones are wider.

## Tests

The tests cover the hi-hat zones, chick, pass-through, and the kick filter. They do not need the DDTi or the IAC Driver.

```bash
source venv/bin/activate
pip install -r requirements.txt
python -m pytest
```
