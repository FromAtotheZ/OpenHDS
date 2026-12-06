"""Exceptions of the scope link. Everything derives from ScopeLinkError."""


class ScopeLinkError(Exception):
    """Base class."""


# ---- raised at once by Link.set / Link.query: the request could never be sent ----

class UnknownCommand(ScopeLinkError):
    """The path is not in the command table (exact scpi.md spelling is required)."""


class NotAllowed(ScopeLinkError):
    """The table has the path, but not in this direction (set on a query-only node, or the reverse)."""


class BadArgument(ScopeLinkError):
    """The argument is not one the firmware is known to accept for this command."""


class ConfirmationRequired(ScopeLinkError):
    """A caution command was requested without `confirmed=True`."""


class GateError(ScopeLinkError):
    """The gate refused the bytes just before the write. Seeing this means a bug above the gate."""


# ---- delivered through the Future: they depend on the scope and the link state ----

class ForeignDevice(ScopeLinkError):
    """The device did not identify as a known model of the HDS200 / HDS300 family (scopelink.models)
    with a known firmware: nothing at all is sent to it after the identity queries, because its
    command tree (and what crashes it) is unknown."""


class PreconditionFailed(ScopeLinkError):
    """The command was not sent because the scope is not in the state it needs (a channel that is
    off, stopped / not stopped, the wrong mode), judged by what the scope last reported."""


class NotAvailable(ScopeLinkError):
    """A patch command on a firmware that does not serve it (stock, safe mode, or no accepted build=)."""


class NotOnThisModel(NotAvailable):
    """The command is not for the model the scope is (scopelink.models.refusal): a timebase it does
    not have, or the signal generator of a model without one. Nothing was sent."""


class ReplyTimeout(ScopeLinkError):
    """No (complete) reply within the command's timeout. `sent` is True when a setter did go out."""

    def __init__(self, message, sent=False):
        super().__init__(message)
        self.sent = sent


class FrameError(ScopeLinkError):
    """A framed reply announced a length the table does not expect; it was drained and dropped."""


class FlashError(ScopeLinkError):
    """Link.read_flash: a piece of the flash came back short (the length 0: refused), the two reads of the flash
    differ, or it reads blank. Nothing of it is to be kept."""


class Cancelled(ScopeLinkError):
    """Link.read_flash was cancelled: the piece on its way was let finish, no other one was asked."""


class TransportError(ScopeLinkError):
    """The USB device is gone or failed."""


class LinkLost(ScopeLinkError):
    """The scope stopped answering (or left the bus). All traffic has stopped; connect again by hand."""


class LinkClosed(ScopeLinkError):
    """The link was closed."""
