"""Start-up: the command line, the Qt application with the mockups' look, the link, the window.

    python -m scopeapp --sim              the simulated scope (a DMX / RDM bus on its inputs)
    python -m scopeapp --sim offline      a simulated scope that is not there (the offline screen)
    python -m scopeapp --sim stock        a simulated scope with the stock firmware
    python -m scopeapp --sim --sim-model HDS2102S_LS
                                          a simulated scope of another model of the family (its internal
                                          name, scopelink.models); with any --sim kind
    python -m scopeapp --sim i2c          a simulated scope with made-up I2C on its inputs and the decoder set
                                          to it; likewise uart, modbus, lin, spi, can, ws2812, nec
                                          (scopeapp.simproto)
    python -m scopeapp --sim bode         a simulated scope with a twin-T notch (1 kHz) between its generator and
                                          CH2, CH1 on the generator, probes x1: for the Bode page
    python -m scopeapp                    the scope on USB
    python -m scopeapp --session FILE     open a saved session at the start
    python -m scopeapp --bridge [PORT]    with the local SCPI bridge on 127.0.0.1:PORT (5025 if not given;
                                          scopeapp.bridge), for pyvisa and scripts on this PC

With SCOPEAPP_FORBID_REAL set, a start without --sim shows the offline screen and never opens USB.
"""
import argparse
import os
import sys


SIM_PROTOCOLS = ("uart", "modbus", "lin", "i2c", "spi", "can", "ws2812", "nec")     # simproto.PROTOCOLS


def parse(argv=None):
    from scopelink import models
    parser = argparse.ArgumentParser(prog="scopeapp", description="OpenHDS Desktop: the PC app for the OWON HDS200 / HDS300 "
                                                                  "handheld scopes.")
    parser.add_argument("--sim", nargs="?", const="bus", choices=("bus", "offline", "stock", "safe", "bode") + SIM_PROTOCOLS,
                        help="use a simulated scope instead of USB (bus: with DMX / RDM traffic; offline: not there; "
                             "stock / safe: other firmware states; bode: a notch filter for the Bode page; uart, lin, i2c, spi, can, ws2812, nec: with a made-up "
                             "signal of that protocol, and the decoder set to it)")
    parser.add_argument("--sim-model", choices=sorted(models.MODELS), default=models.DEFAULT.name, metavar="NAME",
                        help="the model the simulated scope is, by its internal name: " + ", ".join(sorted(models.MODELS))
                             + f" (default {models.DEFAULT.name})")
    parser.add_argument("--session", metavar="FILE", help="open this saved session at the start")
    parser.add_argument("--compact", action="store_true", help="start in the compact window")
    parser.add_argument("--keep", type=int, default=2000, metavar="N", help="captures the history keeps (default 2000)")
    parser.add_argument("--bridge", nargs="?", type=_port, const=5025, default=None, metavar="PORT",
                        help="switch the local SCPI bridge on: programs on this PC (pyvisa, scripts) send SCPI lines to "
                             "127.0.0.1:PORT (default 5025) and the app passes them through its gate")
    return parser.parse_args(argv)


def _port(text):
    if not text.isdigit() or not 1 <= int(text) <= 65535:
        raise argparse.ArgumentTypeError(f"{text!r} is not a port number (1 to 65535)")
    return int(text)


def make_app(argv=None):
    """The QApplication with fonts and style sheet set (one per process)."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen" and os.name == "nt":
        # the offscreen platform knows no system fonts unless it is told where they are
        os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
    from PySide6 import QtGui, QtWidgets
    from . import theme
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv or sys.argv[:1])
    from . import gcguard
    gcguard.install(app)                            # cycles are collected on this thread only (gcguard's docstring)
    if not app.property("scopeapp_look"):           # once: setting a style sheet restyles every widget alive
        app.setProperty("scopeapp_look", True)
        app.setApplicationName("OpenHDS Desktop")
        # title bar and taskbar; the file sits beside this module, also inside a built program
        app.setWindowIcon(QtGui.QIcon(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")))
        app.setStyle("Fusion")
        app.setFont(theme.ui_font(14))
        app.setStyleSheet(theme.stylesheet())
    return app


def make_simulator(kind="bus", model="HDS2202S_LS"):
    """The simulated scope for --sim <kind>, of this model (--sim-model)."""
    from . import simbench
    if kind in SIM_PROTOCOLS:
        from . import simproto
        return simproto.ProtocolSim(kind, build=simbench.CURRENT_BUILD, model=model)
    if kind in ("stock", "safe"):
        return simbench.BenchSim(firmware=kind, model=model)
    sim = simbench.BenchSim(build=simbench.CURRENT_BUILD, model=model)      # the patched firmware as it is now
    if kind == "offline":
        sim.disappear()
    if kind == "bode":                          # a circuit on the generator: the Bode page has something to measure
        sim.circuit = simbench.twin_t(1000.0)
        for channel in sim.s["ch"]:
            channel.update(probe="1X", offset=0)
        sim.s["levels"][("CH1", "DC")] = 0.0
    return sim


def sim_decoder(kind):
    """The decoder settings the app starts with on the simulator `kind`: for one that plays another
    protocol than DMX / RDM the settings its records are read with, else None (as they are)."""
    if kind in SIM_PROTOCOLS:
        from . import simproto
        return simproto.decoder_settings(kind)
    return None


def make_client(sim=None, **link_options):
    """The ScopeClient: on the simulated scope `sim`, or on USB when there is none. It also knows
    how to see whether its scope is on the bus, and what its drive is for a firmware update."""
    from . import links
    from .worker import ScopeClient
    if sim is not None:
        def sim_drives():                       # the simulated scope's drive: a temp folder (for the update dialog)
            from .simdrive import SimDrives
            return SimDrives(sim)
        return ScopeClient(lambda tap: links.open_sim(sim, tap=tap, **link_options), simulated=True,
                           presence=links.SimPresence(sim), make_drives=sim_drives)

    def real_drives():
        from .drive import WindowsDrives
        return WindowsDrives()
    return ScopeClient(lambda tap: links.open_usb(tap=tap, **link_options), simulated=False,
                       presence=links.UsbPresence(), make_drives=real_drives)


def main(argv=None):
    args = parse(argv)
    app = make_app()
    from .bench import Bench
    sim = make_simulator(args.sim, args.sim_model) if args.sim else None
    client = make_client(sim)
    bench = Bench(client, history_limit=max(1, args.keep))
    if sim_decoder(args.sim) is not None:
        bench.view.settings.set_decoder(sim_decoder(args.sim))
    bench.window.show()
    if args.compact:
        bench.window.set_compact(True)
    if args.session and not bench.open_session(args.session):
        print(f"could not open {args.session}", file=sys.stderr)
    if args.bridge is not None and not bench.bridge.start(args.bridge):
        print(f"SCPI bridge: {bench.bridge.error}", file=sys.stderr)
    client.open()
    code = app.exec()
    bench.shutdown()
    return code
