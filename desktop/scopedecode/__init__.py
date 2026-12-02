"""scopedecode: DMX512 / RDM packets from a record of the scope's samples, decoded on the PC.

No GUI, no USB: numpy arrays in, dataclasses out.

    import scopedecode
    packets = scopedecode.decode(samples, sample_rate)              # samples: the raw signed 8-bit codes
    packets = scopedecode.decode(samples, sample_rate, inverted=True)     # a line that rests low
    for p in packets:
        p.kind            # PacketKind.DMX (start code 0), RDM (0xCC), OTHER, NO_BREAK (no break in front)
        p.start           # index of its first sample
        p.break_us, p.mab_us
        p.data, p.flags   # the bytes, and per byte ByteFlag.OK / UNCERTAIN / FRAMING_ERROR
        p.complete        # False: the record ends inside it
        p.rdm             # RdmHeader (source, destination, command, pid, parameter_data, checksum_ok, ...)
        p.break_span      # where it is, as sample indexes: (first low sample of the break, first sample of the
        p.mab_span        #   mark after it), (that sample, first sample of the first start bit),
        p.spans           #   and per byte (first sample of its start bit, last sample of its 2nd stop bit)
        p.end             # the last sample of its last byte

A record with more than one sender (an RS-485 bus: a controller and responders, each at its own
levels), or a trace that happens to sit badly in the 4-code bins of the level search, can cost
decode() a packet, because it finds one set of levels for the whole record. For those:

    packets = scopedecode.decode_senders(samples, sample_rate)      # same arguments, same result type;
                                                                    # p.local: found in a stretch decoded on its own

It tries doubtful readings again half a bin away, decodes what no packet covers on its own, and
decodes a bus with an idle level burst by burst. What that reaches, and what it does not, is in
`senders`. `good_bytes(packets)` and `doubtful(packets)` are its two measures of a reading; a
caller that has to choose a polarity can use the same.

The bit rate is fixed at 250 000. The decoder follows from the samples per bit, sample rate / 250 000
(`decoder_for` tells which):

    4 or a higher whole number   "reference"   the full-rate decoder (1 MSa/s and faster on this scope)
    2                            "amp2"        500 kSa/s: good enough for a long window; doubtful bytes are flagged
    1                            "mid1"        250 kSa/s: a clean, crystal-timed DMX source only; not for RDM replies

What each needs and how it did on real captures is in `decoders` and in analysis/low_rate_decode.md.
Everything else is an error, never a guess: UnsupportedRate (3 samples per bit, 2.5, less than 1,
...), NoLevels (the samples do not show two signal levels: a flat line, or too small on the
screen), BadSamples (not a row of 8-bit codes). All are DecodeError, a ValueError.

The caller knows two things this package cannot find out:
  - the polarity. Mark must be the high level; say inverted=True for a line that rests low (the
    scope's generator output, a probe on the B wire). The wrong choice gives packets full of
    framing errors, not an error.
  - where the record stops being valid. A record read from the scope with both channels has a few
    samples at its end that do not continue the signal (the experiment cut 32, TAIL_SAMPLES): cut
    them off first, or the last byte may be read from them.

The decoders are those of experiments/low_rate/lowrate.py, ported unchanged; the tests compare
every event with that file on its device captures.
"""
from . import core, decoders, levels, packets, senders
from .core import BIT_RATE, RATE_TOLERANCE, BadSamples, DecodeError, NoLevels, UnsupportedRate, decoder_for
from .packets import ByteFlag, Packet, PacketKind, RdmHeader
from .senders import bursts, decode_senders, doubtful, good_bytes

__all__ = ["decode", "decode_senders", "decoder_for", "good_bytes", "doubtful", "bursts", "Packet", "PacketKind",
           "ByteFlag", "RdmHeader", "DecodeError", "UnsupportedRate", "NoLevels", "BadSamples", "BIT_RATE",
           "TAIL_SAMPLES", "core", "decoders", "levels", "packets", "senders"]

TAIL_SAMPLES = 32           # samples the experiment cut from the end of a two-channel record (see above)


def decode(samples, sample_rate, inverted=False):
    """The packets in one record: a list of Packet, in the order they appear (empty if there is none).

    samples      the record's signed 8-bit codes, one per sample (numpy int8 as read from the scope,
                 or any whole-number array within -128..127). Not changed.
    sample_rate  samples per second; it picks the decoder (see decoder_for)
    inverted     True for a line whose mark is the low level: the samples are flipped first (-128
                 becomes +127, the top code)

    Raises UnsupportedRate, BadSamples or NoLevels instead of decoding what it cannot decode."""
    name, spb = decoder_for(sample_rate)
    return core.decode_codes(core.as_codes(samples, inverted), name, spb, sample_rate)
