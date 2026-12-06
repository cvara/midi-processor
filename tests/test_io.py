"""Port wiring stays the same: DDTi in, IAC Driver Bus 1 out, no hardware required."""

import mido
import pytest

from midi_processor import MidiProcessor, main, run_loop


def cc(value, channel=0):
    return mido.Message('control_change', channel=channel, control=4, value=value)


def note_on(note, velocity=100, channel=0):
    return mido.Message('note_on', channel=channel, note=note, velocity=velocity)


class FakeIn:
    def __init__(self, messages, interrupt_after=None):
        self.messages = list(messages)
        self.interrupt_after = interrupt_after
        self.closed = False

    def __iter__(self):
        for index, msg in enumerate(self.messages):
            if self.interrupt_after is not None and index == self.interrupt_after:
                raise KeyboardInterrupt
            yield msg

    def close(self):
        self.closed = True


class FakeOut:
    def __init__(self):
        self.sent = []
        self.closed = False

    def send(self, msg):
        self.sent.append(msg)

    def close(self):
        self.closed = True


def test_run_loop_forwards_processed_messages_in_order_and_closes():
    snare = note_on(38, 40, channel=9)
    incoming = FakeIn([cc(60), snare])
    outgoing = FakeOut()
    run_loop(MidiProcessor(), incoming, outgoing)

    assert incoming.closed and outgoing.closed
    assert len(outgoing.sent) == 4
    assert outgoing.sent[0].type == 'control_change'
    assert outgoing.sent[0].value == 120
    assert outgoing.sent[0].channel == 9
    assert outgoing.sent[1].type == 'note_on' and outgoing.sent[1].note == 21
    assert outgoing.sent[2].type == 'note_off' and outgoing.sent[2].note == 21
    assert outgoing.sent[3] is snare


def test_run_loop_stops_on_keyboard_interrupt_and_closes_ports():
    first = note_on(38, 10, channel=9)
    incoming = FakeIn([first, note_on(48, 10)], interrupt_after=1)
    outgoing = FakeOut()
    run_loop(MidiProcessor(), incoming, outgoing)
    assert outgoing.sent == [first]
    assert incoming.closed and outgoing.closed


def _patch_ports(monkeypatch, open_input, open_output):
    monkeypatch.setattr(mido, 'open_input', open_input)
    monkeypatch.setattr(mido, 'open_output', open_output)


def test_main_opens_ddti_and_iac_bus(monkeypatch):
    opened = []

    def open_input(name=None, **kwargs):
        opened.append(('in', name))
        return FakeIn([])

    def open_output(name=None, **kwargs):
        opened.append(('out', name))
        return FakeOut()

    _patch_ports(monkeypatch, open_input, open_output)
    main()
    assert opened == [('in', 'DDTi'), ('out', 'IAC Driver Bus 1')]


def test_main_falls_back_to_the_default_input(monkeypatch):
    opened = []

    def open_input(name=None, **kwargs):
        opened.append(name)
        if name == 'DDTi':
            raise OSError('DDTi is not connected')
        return FakeIn([])

    def open_output(name=None, **kwargs):
        opened.append(name)
        return FakeOut()

    _patch_ports(monkeypatch, open_input, open_output)
    main()
    assert opened == ['DDTi', None, 'IAC Driver Bus 1']


def test_main_exits_when_no_input_is_available(monkeypatch):
    def open_input(name=None, **kwargs):
        if name == 'DDTi':
            raise OSError('missing')
        raise RuntimeError('no default input')

    def open_output(name=None, **kwargs):
        raise AssertionError('output should not be opened')

    _patch_ports(monkeypatch, open_input, open_output)
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


def test_main_closes_input_and_exits_when_output_fails(monkeypatch):
    incoming = FakeIn([])

    def open_input(name=None, **kwargs):
        return incoming

    def open_output(name=None, **kwargs):
        raise OSError('IAC Driver is offline')

    _patch_ports(monkeypatch, open_input, open_output)
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    assert incoming.closed
