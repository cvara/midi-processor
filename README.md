# midi-processor

A real-time MIDI processor that does the following:

- Reads from a DDTi input device
- Remaps hi-hat notes to EZdrummer zones based on pedal position (CC4)
- generates pedal chick events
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
pip install mido python-rtmidi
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

## Note mapping

Hi-hat notes are mapped to one of 7 open/close zones depending on pedal position. Zones 0 (tight) through 6 (fully open) each correspond to a distinct EZdrummer note for both edge and tip articulations. The eighth EZdrummer articulation (open 7, edge 124 / tip 17) is still recognized on input, but it is not an output zone, so the remaining zones are wider.
