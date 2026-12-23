# midi-processor

A real-time MIDI processor that does the following:

- Reads from a DDTi input device
- Remaps hi-hat notes to EZdrummer zones based on pedal position (CC4)
- generates pedal chick events
- optionally drops a quiet second kick caused by beater bounce
- optionally drops a snare retrigger that lands a few tens of milliseconds after a hard hit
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
| `KICK_DOUBLE_HIT_WINDOW_MS` | `240` | How long after an accepted kick a quieter hit counts as a bounce |
| `KICK_BOUNCE_VELOCITY_PERCENT` | `80` | Drop a kick in that window at or below this percent of the accepted hit |
| `SNARE_DOUBLE_HIT_FILTER_ENABLED` | `True` | Drop a snare retrigger. `False` turns the filter off |
| `SNARE_NOTES`            | `{38}` | Snare note numbers. 38 is GM Acoustic Snare (MIDI Monitor **D1**) |
| `SNARE_DOUBLE_HIT_WINDOW_MS` | `30` | How long after an accepted snare a same-or-quieter hit counts as a retrigger |
| `SNARE_DOUBLE_HIT_VELOCITY_PERCENT` | `100` | Drop a snare in that window at or below this percent of the accepted hit |

## Kick double-hit filter

A mesh kick with a physical beater can bounce back into the head. That second hit often lands more than 127 ms later, which is the longest mask the DDTi itself can set, so it reaches this processor as another kick.

On each kick note-on the processor looks at the last kick it **accepted** (the same note and channel) and decides immediately:

- within `KICK_DOUBLE_HIT_WINDOW_MS` (240 ms), and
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
- Real doubles are disappearing: lower one of those. A normal double is about as loud as the first hit, so it stays above 80% and is kept. A softer real kick inside the 240 ms window is dropped too.

Restart the script after editing the constants.

## Snare double-hit filter

A mesh snare can retrigger on a hard hit even with the DDTi Retrigger mask at 127 and X-Talk raised. The false second hit is a different shape from a kick bounce: it arrives only about 17 ms later, and its velocity stays close to the first hit. One capture was velocity **54** after velocity **61** (about 88.5%). The kick filter's 80% cutoff would keep that second note.

On each snare note-on the processor looks at the last snare it **accepted** (the same note and channel) and decides immediately:

- within `SNARE_DOUBLE_HIT_WINDOW_MS` (30 ms), and
- velocity at or below `SNARE_DOUBLE_HIT_VELOCITY_PERCENT` (100%) of that hit

→ the note-on is dropped, and so is the note-off that belongs to it. 100% means a repeat that is as loud as the accepted hit, or quieter, is dropped. That catches 61 → 54 and an equal-velocity retrigger. A louder second hit inside the window is kept. Raise the percent above 100 if a slightly louder retrigger still gets through. 30 ms is long enough for the 17 ms capture and short enough that ordinary snare strokes and rolls stay outside the window. A dropped retrigger leaves the previous accepted hit in place. The decision uses only that hit's time and velocity, so the note is forwarded or discarded as soon as it arrives.

`SNARE_NOTES` defaults to `{38}`. **38** is GM Acoustic Snare. MIDI Monitor shows it as **D1** when middle C is C3, on channel 10. Each note is filtered on its own. The kick filter and the snare filter are independent: turning one off leaves the other running.

### Turn the snare filter off

Any one of these is enough:

```bash
python midi_processor.py --no-snare-filter
```

```bash
SNARE_DOUBLE_HIT_FILTER=0 python midi_processor.py
```

```python
SNARE_DOUBLE_HIT_FILTER_ENABLED = False
```

`SNARE_DOUBLE_HIT_FILTER` accepts `0/false/no/off` and `1/true/yes/on`. `--snare-filter` forces it back on when the environment variable has turned it off. `--no-kick-filter` and `--no-snare-filter` can be combined.

### Tune the snare filter

Run with debug logging and play a few hard hits, then a real double:

```bash
python midi_processor.py --debug
```

Each dropped snare is logged with its note, channel, velocity, the previous accepted velocity, and how many milliseconds separated them.

- Retriggers still get through: raise `SNARE_DOUBLE_HIT_WINDOW_MS` toward 40, or raise `SNARE_DOUBLE_HIT_VELOCITY_PERCENT` above 100 if the second hit is louder than the first.
- Real strokes are disappearing: lower the window toward 20 ms, or lower the percent. A normal second stroke is later than 30 ms, so it is kept.

Restart the script after editing the constants.

## Note mapping

Hi-hat notes are mapped to one of 7 open/close zones depending on pedal position. Zones 0 (tight) through 6 (fully open) each correspond to a distinct EZdrummer note for both edge and tip articulations. The eighth EZdrummer articulation (open 7, edge 124 / tip 17) is still recognized on input, but it is not an output zone, so the remaining zones are wider.

## Tests

The tests cover the hi-hat zones, chick, pass-through, the kick filter, and the snare filter. They do not need the DDTi or the IAC Driver.

```bash
source venv/bin/activate
pip install -r requirements.txt
python -m pytest
```
