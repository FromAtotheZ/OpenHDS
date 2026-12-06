# Reporting a problem privately

Some faults in OpenHDS could damage a scope, change what it measures, or let a file or a program do something to a
scope that its owner did not ask for. Please report those privately, so that a fixed build can be out before the
problem is public.

## How

Use GitHub's private vulnerability reporting: on the repository's **Security** tab, choose **Report a
vulnerability**. Only you and the maintainers see the report and what follows. There is no e-mail address for this.

Please give:

- the OpenHDS build (`build=` in the answer to `:DECode?`, or the System list's About page) and the scope's model;
- what you sent or did, step by step, from a known state, and what happened;
- whether you saw it on a scope, in the emulator, in the app's simulated scope, or found it in the code.

Please do **not** attach OWON's firmware files, flash dumps or backups of your scope, recordings of a real bus with
device IDs in them, or your scope's serial number (the About page shows it: cover it in a picture).

This is a hobby project: there is no promised response time, but a report that can hurt a scope comes first. Once a
fix is released the report is published with it, with your name if you want it there.

## What belongs here

- **The USB commands on the scope** (`:DECode`, `:MEMory`, `:SNAP`, and the patch's handling of OWON's command table):
  a command or a packet that switches the scope off, makes it hang or restart, writes its flash, changes its
  calibration or protection settings, gets past the refusals (the System key over `:DECode KEY`, the Service
  actions' confirmation on the scope's own keys). [docs/SCPI.md](docs/SCPI.md) says what each command should do.
- **The patch itself**: anything that keeps working in safe mode although it should not, or a way to write the
  flash or reset the chip from the patch's code.
- **The patcher page** (`OpenHDS_patcher_build<N>.html`, `tools/patcher.html`) and `tools/fwpatch.py`: a file it
  makes that is not the package the patch describes, a patch accepted for the wrong OWON file, or the page sending
  anything anywhere or running something out of a file it reads.
- **The desktop app**: a command sent that is not on its allow-list (`desktop/scopelink/table.py`), an update that
  installs another file than the one chosen, or a crash or worse from what a scope, a file or a recording feeds it.
- **The release files**: a page or zip whose SHA-256 is not the one in the release notes.

## What does not

- How OWON's own firmware behaves where OpenHDS does not change it: please tell OWON. If OpenHDS makes such a problem
  easier to reach, it does belong here.
- The dangers that are documented already: the factory commands, the shared ground over USB, the risk of an install
  ([README](README.md#disclaimer), [docs/CONTINUING.md](docs/CONTINUING.md#rules-that-keep-a-scope-alive)).
- Builds older than the latest release: try the latest first.

Faults that cannot hurt a scope or its owner are ordinary issues:
[report them there](https://github.com/FromAtotheZ/OpenHDS/issues/new/choose).
