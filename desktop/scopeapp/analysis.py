"""Everything worked out from one capture, in one go: decode, measure, table rows, waveform boxes."""
from dataclasses import dataclass, field

from . import decoding, measure, rows, slots, transactions


@dataclass
class Analysis:
    decoded: object             # decoding.Decoded
    measured: object            # measure.CaptureMeasure
    rows: list                  # rows.PacketRow per packet
    lane: object                # rows.Lane
    slots: object = None        # slots.SlotView: the DMX frames of the capture
    transactions: list = field(default_factory=list)       # transactions.Transaction: its RDM requests and replies

    @property
    def errors(self):
        return sum(1 for r in self.rows if r.is_error)

    @property
    def message(self):
        """Why there are no packets, in words for the packet table."""
        if self.rows:
            return self.decoded.note or ""
        return self.decoded.error or "No packet in this capture."


def analyse(capture, settings=None):
    """Decode and measure a capture with the decoder settings (a decoding.DecoderSettings)."""
    settings = settings or decoding.DecoderSettings()
    if settings.protocol != "dmx":          # UART, Modbus, LIN, I2C, SPI, CAN, WS2812, NEC: read and laid out in protocols
        from . import protocols
        result = protocols.analyse(capture, settings)
        result.decoded.settings = settings
        return result
    decoded = decoding.decode_capture(capture, settings.signal, settings.polarity)
    decoded.settings = settings
    measured = measure.measure_capture(capture, decoded)
    return Analysis(decoded, measured, rows.capture_rows(decoded, measured), rows.lane(decoded, measured),
                    slots.view(decoded, measured), transactions.pair(capture, decoded, measured))
