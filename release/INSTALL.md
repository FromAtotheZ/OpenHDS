# Installing OpenHDS on an OWON HDS200 or HDS300 scope

Installing OpenHDS works like any OWON firmware update: the patcher page makes the OpenHDS file from OWON's own
firmware file for your model, you copy it onto the scope, and switch it off and on. Going back works the same way
with OWON's own file ([Going back to OWON's firmware](#going-back-to-owons-firmware)).

**Good to know**
- OpenHDS has been developed and used on an **HDS2202S**, and a user has installed it on an **HDS242S** and
  reported it working. The other models in the table run the same program and should work: if you try yours, a
  short report helps
  ([If you try it on an untested model](#if-you-try-it-on-an-untested-model)).
- Should an install ever leave the scope dark, it can be written back with a debug probe (SWD). If you have one,
  a backup before the first install makes that easy: [docs/RECOVERY.md](../docs/RECOVERY.md).
- OpenHDS is an independent project, not made or supported by OWON, and comes as is
  ([disclaimer](../README.md#disclaimer)).

## Which scopes

OWON's current firmware files for the models below are basically one file under different names: the program
inside is the same in all of them, byte for byte, and each scope works out at start which model it is. Within one
version line (V2, V4 or V8) the files differ only in the model name; between the lines only the part for the
scope's signal hardware differs, which OpenHDS leaves as it is. So each model gets the same OpenHDS, made from OWON's
own file for that model, and it should work on all of them.

| Your model | OWON's file you need (entry on OWON's download page) | Status |
|---|---|---|
| HDS2202S | HDS2202S_V2 (V2.5.1) | **tested** |
| HDS3202S | HDS3202S_V2 (V2.5.1) | should work: the same file as the HDS2202S's but for the name |
| HDS2202 | HDS2202_V2 (V2.5.1) | should work: the same file as the HDS2202S's but for the name. It has no generator, so the generator features do nothing |
| HDS2102S | HDS2102S_V4 (V4.7.1) | **works**: installed by a user, who reported back ([report](https://github.com/FromAtotheZ/OpenHDS/issues/21)) |
| Hanmatek HO102S (an HDS2102S inside) | HDS2102S_V4 (V4.7.1): the HDS2102S's file | **works**: installed by its owner, who reported back ([report](https://github.com/FromAtotheZ/OpenHDS/issues/24)) |
| HDS2102, HDS310S | HDS2102_V4, HDS310S_V4 (V4.7.1) | should work: the same file as the HDS2102S's but for the name |
| HDS242S | HDS242S_V8 (V8.8.2) | **works**: installed by a user, who reported back ([report](https://github.com/FromAtotheZ/OpenHDS/issues/2)) |
| HDS242 | HDS242_V8 (V8.8.2) | **works**: installed by a user, who reported back ([report](https://github.com/FromAtotheZ/OpenHDS/issues/13)) |
| HDS272 | HDS272_V8 (V8.8.2) | **works**: installed by a user, who reported back ([report](https://github.com/FromAtotheZ/OpenHDS/issues/22)) |
| HDS307S | HDS307S_V8 (V8.8.2) | should work: the same file as the HDS242S's but for the name |
| HDS272S, **only if its About page shows V8.x** | HDS272_V8 (V8.8.2): the HDS272's file | should work: the same file as the HDS272's but for the name (see below) |
| Hanmatek HO52, **only if its About page shows V8.x** | HDS242_V8 (V8.8.2): the HDS242's file | **works**: installed by its owner, who reported back ([report](https://github.com/FromAtotheZ/OpenHDS/discussions/18); see below) |

**The HDS272S on V8.** OWON offers no V8 file for the HDS272S. Its files of every other version are the HDS272's
with another model name and nothing else changed, so the page makes the HDS272S file from OWON's HDS272 V8 file.
When you choose that file, the page asks which scope it is for:
- the HDS272 with OpenHDS;
- the HDS272S with OpenHDS;
- the HDS272S with OWON's own firmware and no OpenHDS. This is your way back, because OWON has no file of its own
  for it.

An HDS272S whose About page shows V6.x (or older) refuses these files: it beeps three times, shows "upgrade
error 4" and starts as before, unchanged. A scope only takes files of its own first version number. For V3 to V6
there are experimental builds (see "Experimental: older firmware" below).

**The Hanmatek HO52** is an OWON inside (its internal name is `HDS252_1`), and Hanmatek offers no update file for it.
From build 30469525 on the page makes its files from OWON's HDS242 V8 file. When you choose that file, the page asks
which scope it is for:
- the HDS242 with OpenHDS;
- the HO52 with OpenHDS;
- the HO52 with OWON's own firmware V8.8.2 and no OpenHDS.

If your HO52's About page shows an older version than V8.8.2 (the one in the report came with V8.6.4), install the
third one first, and then OpenHDS. The third one is also your way back. Nobody has tried an HO52S yet.

**Another scope sold under another brand's name.** Other companies sell these scopes by names of their own, and a scope
only takes a file with its own name in it. Choose the update file your seller gives you. From build 30469525 on the
page compares it with OWON's files: if nothing but the model name differs, the page makes the OpenHDS file, says whose
file yours is, and keeps your scope's name in it. If anything else differs, it makes nothing and shows the file's size
and SHA-256. Put that in a [report](https://github.com/FromAtotheZ/OpenHDS/issues/new/choose) then. The PC app only
talks to the models in the table above, so a report helps there too.

**Experimental: the newer board (HDS320S on V6.1.0, HDS242S on V11.0.0).** Newer scopes have another board inside
(1 MB of flash) and another program. OpenHDS is built for two of these programs. The one for V11.0.0 has been
installed on an HDS242S by its owner and works ([report](https://github.com/FromAtotheZ/OpenHDS/issues/10)). The one for V6.1.0 has run **in an emulator only**;
nobody has installed it. If the scope does not start afterwards, the only way back is a debug probe (SWD, an ST-Link
for example). So install one of these only if you have such a probe, have read out the scope's whole flash with it
first, and can write it back.

| Your scope | The file the page needs | Status |
|---|---|---|
| HDS320S whose About page shows V6.1.0 | OWON's V6.1.0 package for it (model name inside: `HDS2202SE_LSc`) | **untried**, emulator only |
| HDS242S whose About page shows V11.0.0 | a stock package made from a flash backup of such a scope: OWON offers no V11 file | **works** on one, installed by its owner ([report](https://github.com/FromAtotheZ/OpenHDS/issues/10)) |

- **HDS320S, V6.1.0:** no bootloader of this scope has been read. How it checks and erases is assumed to be what the
  V11 scope's bootloader does, and the patched file is longer than OWON's own, so it depends on that. OpenHDS's
  multimeter features are left out on this one: the multimeter is OWON's own screen, and the Meter rows in the
  lists are grey. Everything else is the same as on the other models.
- **HDS242S, V11.0.0:** the stock package is not an OWON download. It is made from one owner's backup and is not
  published, so for now only that owner can use this entry. The page says "made from a backup" for it.
- Both programs have OWON's own FFT and Wave Calc. While one of them is on, the OpenHDS plot screens stand back.
- The page finds the right patch by the file you give it, so a V8 file never gets a V11 patch or the other way round.
- If you do try one, please [report](https://github.com/FromAtotheZ/OpenHDS/issues/new/choose) what happened.

**Experimental: older firmware (HDS2102 / HDS2102S on V1.5.1 and V2.0.4, HDS242 / HDS242S / HDS272 / HDS272S on V3.3.3,
V4.6.1, V5.7.1 and V6.1.0).** These scopes run an older program that OWON still offers for download, and a scope cannot
move to a newer line (the first number of the version is tied to the board inside). Since 2026-12-20 the page also patches
these files. The builds have run **in an emulator only**: nobody has installed one. If the scope does not start
afterwards, the only way back is a debug probe (SWD, an ST-Link for example). So install one only if you have such a probe,
have read out the scope's whole flash with it first ([docs/RECOVERY.md](../docs/RECOVERY.md)), and can write it back.

| Your scope, and the version its About page shows | OWON's file you need (entry on OWON's download page) | Status |
|---|---|---|
| HDS2102S or HDS2102 on V1.5.1 | HDS2102Sv1.5.1, HDS2102v1.5.1 | **untried**, emulator only |
| HDS2102S or HDS2102 on V2.0.4 | HDS2102S_v2.0.4, HDS2102_v2.0.4 | **untried**, emulator only |
| HDS242S, HDS242, HDS272S or HDS272 on V3.3.3 | HDS242SV3, HDS242V3, HDS272SV3, HDS272V3 | **untried**, emulator only |
| HDS242S, HDS242, HDS272S or HDS272 on V4.6.1 | HDS242SV4, HDS242V4, HDS272SV4, HDS272V4 | **untried**, emulator only |
| HDS242S, HDS242, HDS272S or HDS272 on V5.7.1 | HDS242Sv5.7.1, HDS242v5.7.1, HDS272Sv5.7.1, HDS272v5.7.1 | **untried**, emulator only |
| HDS242S, HDS242, HDS272S or HDS272 on V6.1.0 | HDS242Sv6.1.0, HDS242v6.1.0, HDS272Sv6.1.0, HDS272v6.1.0 | **untried**, emulator only |

On OWON's download page, type the version in the last box as the entry shows it (`V3`, `v5.7.1`, `v2.0.4`).

- **Way back:** OWON's own file of your version, installed the same way. In safe mode (Back held at power-on) the
  scope works as with OWON's firmware, so the install route stays open as long as the scope starts.
- **What the older program has that differs:** there is no probe unit (A) and no user ratio, so those rows are grey; the
  wave file is in millivolts, as OWON's own export of these versions writes it; the first arrow press after a menu key
  does nothing, as on OWON's own firmware of these versions. On V2.0.4 the generator's AttALT waveform is AmpALT played
  backwards (V2.0.4 has too little room otherwise; OWON's later V7.1.1 does the same).
- **Fixed on the way:** OWON's own firmware of these versions stops (the scope must be switched off) when a USB command
  gives a value it does not know, for example `:ACQuire:DEPMem 9K`, `:ACQuire:MODe XX` or `:FUNCtion XX`. With OpenHDS such
  a command is refused.
- **The PC app** does not know these versions yet: their USB commands are named and answered differently.
- **Not checked:** the bootloader of these boards. One board of this program generation has been read (an HDS272S on V7.1.1),
  and its updater takes a file of the full program slot, which the patched file is. The others are assumed to be the same.
- If you do try one, please [report](https://github.com/FromAtotheZ/OpenHDS/issues/new/choose) what happened, good or bad.

**Not supported:**
- **The HDS272S on V7.x** and other versions that OWON offers no download of (V7.1.1, V3.0.1): the page needs OWON's
  file of exactly the version the scope runs.
- **Models not in the tables.**

`models.md` beside the patch files lists the exact size and SHA-256 of each OWON file.

## What you need

- **Your scope's current firmware version:** on the About page of the System menu (*System*, then *System*, the
  soft key *1/2* to turn to page 2/2, then *About*). Its first number must be the one in the table (2, 4 or 8; for the experimental builds, the version must be exactly one of theirs). Your
  scope already runs a version of that line, so it has the right FPGA part.

  ![OWON's About page: model and version](../docs/img/owon_about.png)
- **OWON's own update file for your model**, from OWON's download page
  [en.owon.com.cn/download.html](https://en.owon.com.cn/download.html):
  1. Under *Exact Search*, choose *Digital Oscilloscope* and *Handheld Oscilloscope*, then the model from the
     table below.
  2. In the last box, type the version from the table: only that. A full file name such as `HDS272_V8` finds
     nothing.
  3. Open the tab *Latest Firmware*. It shows the entry in the table. Download it and unpack the zip. The file
     inside is `Scope.upp`.

  ![OWON's download page with the boxes filled in for an HDS2202S](../docs/img/owon_download.png)

  For an HDS2202S: 1 and 2 the categories, 3 the model, 4 the version, 5 the tab *Latest Firmware*, 6 the download
  button. Step by step, with a check of the file:
  [Getting OWON's firmware](https://github.com/FromAtotheZ/OpenHDS/wiki/Getting-OWON-firmware) in the wiki.

  | Your scope | Model to choose | Version to type | Entry it shows |
  |---|---|---|---|
  | HDS2202S | HDS2202S | `V2` | HDS2202S_V2 |
  | HDS3202S | HDS3202S | `V2` | HDS3202S_V2 |
  | HDS2202 | HDS2202 | `V2` | HDS2202_V2 |
  | HDS2102S | HDS2102S | `V4` | HDS2102S_V4 |
  | HDS2102 | HDS2102 | `V4` | HDS2102_V4 |
  | HDS310S | HDS310S | `V4` | HDS310S_V4 |
  | HDS242S | HDS242S | `V8` | HDS242S_V8 |
  | HDS242 | HDS242 | `V8` | HDS242_V8 |
  | HDS272 | HDS272 | `V8` | HDS272_V8 |
  | HDS307S | HDS307S | `V8` | HDS307S_V8 |
  | HDS272S, only if it shows V8.x | **HDS272** | `V8` | HDS272_V8 (OWON has no HDS272S V8 file; the patcher page makes yours from this one) |

  OpenHDS does not contain OWON's firmware: it only works together with OWON's exact file.
- **The patcher page** `OpenHDS_patcher_build<N>.html` from the release, and a web browser (Firefox, Edge or
  Chrome). It holds the patches for every model, so it and OWON's `Scope.upp` are the only two files you need. The
  release's `patch-files-for-python_build<N>.zip` holds the same patches for the Python tool (below); you do not
  need it with the page.
- **A USB cable and a charged battery.**

**Check the page you downloaded.** The release notes end with the SHA-256 of each file of the release, a long number
that only that exact file has (releases after build-29300615). On Windows, open a Command Prompt in the folder of the download and type

    certutil -hashfile OpenHDS_patcher_build<N>.html SHA256

(with the build number of your file). On macOS it is `shasum -a 256 <file>`, on Linux `sha256sum <file>`. The number
it prints must be the one in the notes' line for `OpenHDS_patcher_build<N>.html` (upper or lower case does not matter).
If it is not, the file is not the one we released: do not use it, download it again from the release page. The same
works for the other files of a release.

## 1. Bring the scope to OWON's current version first

The patched file replaces the scope's main program and nothing else. The other part of an OWON update, the one for
the scope's signal hardware (its FPGA), stays as it is. So the scope must already run OWON's version from the table.
If its About page shows an older version of the same line (for example V2.3.0), install OWON's own file first, in
the way step 3 describes. OWON's update puts the settings back to the factory's, so the scope may come up in Chinese
([seen on an HDS242](https://github.com/FromAtotheZ/OpenHDS/issues/13)). That is nothing to worry about: go on with step 2.

If it shows a **newer** version of the same line (for example V4.10.0 where the table says V4.7.1), the scope
refuses the patched file as too old. Step 2 has an option for that: the forced file.

## 2. Make the patched file

1. Open the patcher page in a browser (double-click the file). It works without a network, and no file is sent
   anywhere. It lists the scopes it has patches for, each with the OWON file it needs.
2. Click **Choose File** (1) and choose OWON's `Scope.upp` for your model. The page recognises which model's file
   it is and uses that model's patch.

   ![The patcher page as it opens](../docs/img/patcher_1_open.png)

3. The result shows in green. Click **Save the patched Scope.upp** (2). The file is also called `Scope.upp`, so
   save it in another folder than OWON's.

   ![The patcher page after choosing OWON's HDS2202S file](../docs/img/patcher_2_done.png)

For OWON's HDS272 V8 file the page asks first which scope it is for: the HDS272, the HDS272S with OpenHDS, or the
HDS272S with OWON's own firmware (the way back). Pick yours; the Save button comes after that. For the HDS242 V8 file
it asks the same about the HDS242 and the Hanmatek HO52.

![The patcher page asks which scope OWON's HDS272 V8 file is for](../docs/img/patcher_3_choice.png)

The page checks OWON's file before it starts and the result when it is done. If it says "Not done" (in red), it
tells you what is wrong with the file and makes nothing. A file of a model or version it has no patch for is
refused, with the list of the files it does patch.

![The patcher page refuses a file it has no patch for](../docs/img/patcher_4_not_done.png)

Keep OWON's file. You need it to go back.

### If your scope shows a newer version: the forced file

OWON gives some scopes a newer firmware than the one on its download page (V4.9 and V4.10 on the HDS2102S and
HDS310S have been seen, and V2.7 on the HDS2202S). Such a scope refuses the patched file with "upgrade error 4",
because the file's version is older than its own, and stays as it was.

To install OpenHDS anyway:

1. Make the patched file as above, from OWON's file of the table.
2. Tick **My scope shows a newer version than this file's** and type the version from your scope's About page,
   for example `V4.10.0`.
3. Save the file and install it as step 3 describes.

The forced file is the same patched file with a mark after its version (`V4.7.1zz`). The scope's updater takes a
file with that mark whatever version it runs; OWON's own service files use the same mark. Afterwards the About page
shows the file's version (V4.7.1).

What to know before you do it:

- **Only within the same first number.** The first number of the version stands for the board inside the scope
  (V4.x is one board, V8.x another). The page makes a forced file only when your scope's version starts with the
  same number as the file's, and refuses otherwise. A scope whose first number has no file in the tables (an
  HDS272S on V7, for example) has another board: there is no OpenHDS for it yet. (For V6.1.0 on the HDS320S, V11.0.0
  on the HDS242S and the older firmware of the HDS2102(S) and HDS242/272(S) there are experimental builds: see "Which
  scopes".)
- **You get the older program.** OpenHDS is built on OWON's V2.5.1 / V4.7.1 / V8.8.2 program. What OWON added in
  the newer version is gone while OpenHDS is installed.
- **Going back.** OWON's file from their download page installs normally afterwards and gives you OWON's firmware
  of that version (V4.7.1). To get your newer version back you need its own file, which OWON sends on request
  (ask their support, with your serial number).
- **The screen may stay dark, and OWON's file from the download page may not bring it back.** We compared OWON's
  V4.10.0 with V4.7.1: the newer program knows a second kind of display that the older one does not, and a setting
  stored in each scope at the factory says which kind it has. On a scope with the second kind, the older program,
  which OpenHDS is built on, never switches the display on. Whether such scopes were sold we do not know, and even
  for the first kind the two programs reach the display in slightly different ways. OWON's V4.7.1 file is that
  older program too, so the sure way back is the file of your own version. **Have that file before you start**,
  and do not use the forced file without it. (Your scope's display setting can be read out first; ask in an
  [issue](https://github.com/FromAtotheZ/OpenHDS/issues/new/choose) and we help.)
- **Your settings go back to the defaults and the scope's own drive is formatted.** The newer firmware keeps its
  settings in another layout, so neither program can read what the other saved, and OWON's firmware then starts
  from the defaults and formats the drive. **Copy your files off the scope first.** The same happens when you go
  back.
- **Run Auto Calibration afterwards** (and again after going back): its last result is kept with the settings.
  The factory calibration is stored apart from the settings and neither program changes it here; we saw that
  with OWON's programs in an emulator and have not tried it on a scope.
- **How far this is checked.** Nobody has reported a forced install of OpenHDS yet, and we have no scope with a
  newer version to try it on. The file itself is made the same way as OWON's own forced files. If you try it,
  please tell us how it went with the model report form below.
- **If the screen stays dark after a forced install:** the scope still runs. Hold **System** for about 4 seconds:
  it shows up on the PC as a USB drive. Copy the `Scope.upp` of your own version there, eject the drive, switch
  the scope off and on, and wait 15 seconds.

With Python: `python tools/fwpatch.py apply Scope.upp patches/<file> --forced V4.10.0`.

**With Python instead of a browser:** unzip `patch-files-for-python_build<N>.zip` from the release. Its `patches/`
folder has one file per model, named after the model and the OWON file it needs, for example
`HDS3202S_build<N>_needs-OWON-HDS3202S_V2.hdspatch`. Then
`python tools/fwpatch.py apply Scope.upp patches/<the file for your model>` writes `patched/Scope.upp`.

## 3. Put it on the scope

1. **Copy off what you want to keep.** Copy everything you want from the scope's drive. An update empties the
   drive and puts the settings back to their defaults, as any OWON update does.
2. **Arm the update.** Connect the scope to the PC and hold the **System** key for about 4 seconds. The scope shows
   up on the PC as a USB drive and is now set to install an update at its next start.

   Or use OWON's menu:
   - Press **System**, turn to page 2/2 with the soft key *1/2*, and press the *USB* key (1) until it shows **MSC**.
     The scope shows up on the PC as a USB drive.
   - Do not press *Default* or *Auto Calibration* on the way (marked red). *Default* is the factory reset: it erases
     the drive and the calibration.

     ![OWON's System menu, page 2/2: USB set to MSC](../docs/img/owon_arm_usb.png)

   - Turn back to page 1/2, press *System*, turn to its page 2/2 and press **Upgrade** (2). The update is now armed.

     ![OWON's System menu, its page 2/2: Upgrade](../docs/img/owon_arm_upgrade.png)
3. **Copy the file.** Copy the patched `Scope.upp` to the top folder of that drive. The name has to be `Scope.upp`.
4. **Restart.** Eject the drive on the PC, then switch the scope off and on.
5. **Wait.** Leave it alone for about 15 seconds. It installs the file and then starts.

If the scope beeps three times and starts as before, it has refused the file (wrong model, wrong version or a
damaged copy) and has changed nothing.

## 4. Check

Press **System**. With OpenHDS, the menu opens as a list at the side of the screen.

![The System list of OpenHDS](../docs/img/scope_system.png)

The pictures of the scope's screen come from the project's emulator, which shows the menus without traces.

## Safe mode

Hold **Back** while you switch the scope on and keep it down for 10 seconds. OpenHDS then stays off until the scope
is switched off, and the scope behaves as it does with OWON's firmware. Use it if a menu or a key does not work as
it should, and to go back to OWON's firmware.

## Going back to OWON's firmware

Do step 3 with OWON's own `Scope.upp`. If the keys do not respond as they should, start in safe mode first.
For the HDS272S on V8, use the page's third choice for OWON's HDS272 V8 file: OWON's own firmware under the HDS272S
name.

## If the scope stays dark after an install

Then the main program was not written properly, and this is the one case USB cannot fix: the program is written
back with a debug probe on the scope's SWD pins ([docs/RECOVERY.md](../docs/RECOVERY.md), part 5 A).

## If you try it on an untested model

Please report what happened, good or bad, with the
[model report form](https://github.com/FromAtotheZ/OpenHDS/issues/new?template=model_report.yml): the model, the
firmware version from the About page, and what you saw. Questions go to
[Discussions](https://github.com/FromAtotheZ/OpenHDS/discussions).
