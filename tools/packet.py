"""MQTT packet formats for the M5 and the M5C. Builds and reads bytes only.

It opens no socket and sends nothing. tools/live.py decides what is sent.

Two header formats exist. Byte 6 of a packet names the format:
- 2: the M5's 64-byte header, with a time and a 37-byte id field.
- 1: a 24-byte header with neither. An M5C sends its messages in this one.

The dashboard reads and writes packets with the pinned reference codec,
which knows both formats. This module holds the per-model choices and a
plain copy of the format, so tests can build packets with no package. The
copy was compared with the reference using real AES. See docs/m5c.md.

What is sent to an M5C is the 64-byte format, the same bytes an M5 gets.
That is what the reference sends, and it is the one tool with M5C users.
Nothing shows that an M5C reads a 24-byte command. SEND is the one place
to change that.

No M5C has been tried. Simulation only.
"""
from types import SimpleNamespace

MODELS = {"V8111": "m5", "V8110": "m5c"}        # the vendor's model code to Unanchored's
HEADER = {2: 64, 1: 24}                         # format byte to header length
ACCEPT = {"m5": (2,), "m5c": (1, 2)}            # formats read from each model
SEND = {"m5": 2, "m5c": 2}                      # format written to each model
CAMERA = {"m5": True, "m5c": False}             # the M5C has no camera and no light
SINGLE = 0xC0                                   # a whole message in one packet


def checksum(data):
    total = 0
    for byte in data:
        total ^= byte
    return total


def frame(kind, cipher, guid="", packet_type=SINGLE, packet_num=0):
    """One packet around an already encrypted payload."""
    if kind not in HEADER:
        raise ValueError("Unknown packet format.")
    if not cipher or len(cipher) % 16:
        raise ValueError("The payload must be whole cipher blocks.")
    size = HEADER[kind] + len(cipher) + 1
    if size > 65535:
        raise ValueError("The payload is too large for one packet.")
    head = b"MA" + size.to_bytes(2, "little") + bytes([5, 1, kind, 5, ord("F"), packet_type]) \
        + packet_num.to_bytes(2, "little")
    if kind == 2:
        name = guid.encode()
        if len(name) > 36:
            raise ValueError("The id is too long.")
        head += bytes(4) + name.ljust(37, b"\0") + bytes(11)
    else:
        head += bytes(12)
    body = head + cipher
    return body + bytes([checksum(body)])


def unframe(payload):
    """Split one packet. Raises ValueError for anything that is not a clean one."""
    if len(payload) < 13 or payload[:2] != b"MA" or checksum(payload):
        raise ValueError("Not a packet.")
    kind = payload[6]
    if kind not in HEADER:
        raise ValueError("Unknown packet format.")
    cipher = payload[HEADER[kind]:-1]
    if not cipher or len(cipher) % 16:
        raise ValueError("The payload is not whole cipher blocks.")
    # The M5 writes the whole length here. What an M5C writes is not known, so it is not checked.
    if kind == 2 and int.from_bytes(payload[2:4], "little") != len(payload):
        raise ValueError("The length does not match.")
    return {"kind": kind, "packet_type": payload[9], "packet_num": int.from_bytes(payload[10:12], "little"),
            "cipher": cipher}


class Codec:
    """Reads packets for telemetry.Readings in place of the reference codec."""
    def __init__(self, kinds, decrypt):
        self.kinds, self.decrypt = kinds, decrypt
        self.MqttMsg, self.MqttPktType = self, SimpleNamespace(Single=SINGLE)

    def parse(self, payload, key):
        got = unframe(payload)
        if got["kind"] not in self.kinds:
            raise ValueError("Unexpected packet format.")
        return SimpleNamespace(m5=got["kind"], packet_type=got["packet_type"],
                               data=self.decrypt(got["cipher"], key)), b""


def sender(model, reference):
    """The function that builds an outgoing packet for this model: (id, data) -> something with pack(key=)."""
    if SEND[model] == 2:
        return reference                        # exactly what the M5 path uses

    def short(guid, data):
        built = reference(guid, data)
        built.m5 = 1                            # the reference then writes the 24-byte header
        return built
    return short
