"""scopeapp: the desktop control app for the OWON HDS2202S and the other models of the HDS200 /
HDS300 family (scopelink.models).

    python -m scopeapp --sim          the simulated scope (nothing touches USB)
    python -m scopeapp --sim --sim-model HDS2102S_LS     ... simulating another model
    python -m scopeapp                the scope on USB
    python -m scopeapp --bridge 5025  ... with the local SCPI bridge on 127.0.0.1:5025 (bridge)

Layout of the package (each module has one job):

  the link
  safety      the SCOPEAPP_FORBID_REAL switch: no USB transport is ever opened while it is set
  links       the only place a scopelink.Link is made (simulator or USB) and the only place that
              looks at USB; also says whether the scope is on the bus (as a scope, or as a drive)
  worker      the thread that owns the Link; ScopeClient is its GUI-thread side (queue in, signals out)
  features    what the connected firmware has, asked by name (`has("plog")`): the build's own
              `:DECode? C` where it sends it, else the build that brought each feature
  connection  when the app looks for the scope by itself, and when it stays away (after Disconnect)
  commandlog  every command and reply as a Qt model, and folded into the rows of the Device dialog
  scopestate  what the scope last said (header, read-backs) and the settings read-back rule
  live        the live view poller: header + both screen traces as fast as the link allows

  captures and what is read out of them
  capture     one record of both channels with the settings it was taken with
  captureloop arm a single shot, wait, read both channels, put back what was changed; a setting
              asked for while it runs is sent between two shots
  window      the three window lengths (8, 16, 32 ms): timebase, decoder, and what each costs
  windowchoice  the user's choice of a window on its way to the scope and back
  history     the last N captures, pin and label
  session     save and reopen a session file (.npz with JSON metadata)
  decoding    scopedecode on a capture: which signal, which polarity
  protocols   the same, with rows and boxes, for the other protocols: UART, LIN, I2C, SPI, CAN, WS2812, NEC
  analysis    decode, measurements, rows and boxes of one capture in one go
  analyser    the same in a thread of its own, for the captures of the loop
  rdm         names for RDM parameters, responses and NACK reasons
  limits      the E1.11 / E1.20 limits
  measure     per-packet timing and levels, checked against the limits
  rows        decoded packets as table rows, detail fields and the boxes along the waveform
  slots       the DMX slots of a frame, and which of them were inside the window
  transactions  RDM requests paired with their replies; the session's device list
  readings    the eight level readings of the Readings tab
  spectrum    the windowed FFT of a channel or A - B, power averaging, peaks, THD / SINAD / ENOB
  stats       min / mean / max / count per measure and sender across a session
  hunt        software triggers: conditions on the decoded content, and what to do on a hit
  sessionlog  the session log and its filters
  recorder    the long-run recorder: what is kept, the memory bound, counts per minute, autosave
  export      a capture and its packets as CSV, the session report as one HTML file
  report      what the session report says, gathered from a session's objects
  units       numbers as the UI prints them

  the scope itself
  keys        the panel keys the Remote screen offers, and which of them ask first
  screenshot  the :SNAP? picture (RGB565) as an image
  remote      the Remote screen's controller: the picture, the keys, a picture after each key
  typed       the gate of the typed command line: only what the command table builds is sent
  linkspeed   how fast the link is: measured by asking, remembered from what went by
  device      the Device dialog's controller: facts, disconnect / connect, restart, the typed line
  scopemenus  the Device dialog's Scope menus page: every list menu as the scope shows it (`:DECode? R`)
  bridge      the local SCPI bridge: lines from programs on this PC (127.0.0.1 only), through the
              typed line's gate and nothing that asks first, one at a time between the app's own
  flashbackup the Device dialog's Backup page: the scope's flash read twice over USB (`:MEMory? F`) and
              written as tools/usb_backup.py writes it; nothing written on cancel or failure
  builds      build numbers of the patched firmware as dates
  package     a firmware package (Scope.upp) read and checked on the PC
  drive       the scope as a drive: find it, copy the package, prove the copy, let go (Windows)
  updater     the firmware update, step by step, with its failure paths

  the scope's two other instruments
  instmode    which mode the scope is in (oscilloscope, multimeter, generator), and the one way the
              app changes it: the user's click, after a question
  meterread   the multimeter's replies read: function, range, reading, overload, REL, HOLD
  meterstats  MIN / AVG / MAX / count, and the charge counter of the DC current function
  metertrend  the trend's columns of lowest and highest reading, in a memory that does not grow
  meterlog    the multimeter log: rows to a CSV file as they come (a row per reading, per interval or
              on change, with a status column and a closing summary line), and the file read back
  meterhold   the holds the Multimeter page keeps itself (Delayed, Stable, Auto): nothing is sent
  meter       the Multimeter page's controller: reads while it may, counts what is confirmed, sends
              a setting only on a click and shows its read-back
  genparams   the generator's parameters per waveform, the limits of this model, typed values, shapes
  generator   the Generator page's controller: reads, checks a value against the limits, sends it,
              shows the read-back; the output switch; the firmware's bus test signals
  bode        the Bode page's arithmetic: a single-bin DFT at the frequency played, gain and phase of
              CH2 against CH1, complex averaging, the -3 dB corners, a notch or centre, the margins
  bodesweep   the Bode page's controller: asks, sweeps the generator over a log grid, captures both
              channels, and puts the generator and the channels back

  the simulator
  simbench    the simulated scope the app runs against: replays recorded captures of a DMX / RDM bus;
              its multimeter measures made-up values that move; circuits of known response for the
              Bode page (RC, twin-T, a loop gain) between its generator and CH2
  synth       made-up bus records (faults on demand) for the simulator and the tests
  synthproto  made-up logic signals of the other protocols, for the same
  simproto    the simulated scope with one of the other protocols on its inputs (`--sim i2c`, ...)
  simscreen   what the simulated scope shows on its own screen
  simdrive    its drive (a folder) and bootloader, for the firmware update

  bench       the controller that ties the above to the views; its parts with a file of their own:
              benchscreens (Remote, firmware update), benchpanels (Multimeter, Generator, Bode),
              benchfiles (sessions, exports), rdmbench (the RDM tab), recorderbench (the Recorder tab,
              the autosave), scopelog (the Scope log tab: the packet log the scope itself keeps),
              spectrumbench (the Spectrum tab)
  app         the command line and start-up
  theme, widgets/, views/   the look: colours and fonts of the mockups, small controls, the screens
              (views/shell: window, navigation, compact mode; views/benchview and its parts plot,
              plotblock, historybar, results, settings, chrome, compact: the Bench screen, with
              the pages spectrumpage, slotspage, rdmpage, recorderpage and scopelogpage of its results panel;
              views/remoteview: Remote; views/meterview with trendplot, and views/generatorview with
              wavepreview: the two instrument pages, and views/bodepage: the Bode plot, each under a
              views/modebar;
              views/devicedialog, views/updatedialog: the dialogs)

All device traffic goes through scopelink (its command table and gate). This package never builds a
command string; it names a table path and a value. The decoding is scopedecode's.
"""
__version__ = "0.2"
