# Installing OpenHDS on an OWON HDS200 or HDS300 scope

This is an unofficial change to the scope's firmware. It does not come from OWON and OWON does not support it.

**Read this first.**
- OpenHDS has been installed and used on **one HDS2202S** only. Every other model in the table below is
  **untested**: the patch is the same program, but nobody has tried it on that model's hardware yet.
- If an install goes wrong, the scope can stay dark. There is then no way to repair it over USB: it has to be
  opened and its program written back with a debug probe (SWD).
- Install it only if you accept that risk. There is no warranty of any kind.

## Which scopes

OWON's current firmware for all the models below runs one and the same program. OpenHDS patches that program, so
each model gets the same OpenHDS, made from OWON's own file for that model.

| Your model | OWON's file you need (entry on OWON's download page) | Status |
|---|---|---|
| HDS2202S | HDS2202S_V2 (V2.5.1) | **tested** |
| HDS3202S | HDS3202S_V2 (V2.5.1) | not tested; the same FPGA design as the tested model |
| HDS2202 | HDS2202_V2 (V2.5.1) | not tested; the same FPGA design; no generator, so the generator features do nothing |
| HDS2102S, HDS2102, HDS310S | HDS2102S_V4, HDS2102_V4, HDS310S_V4 (V4.7.1) | not tested; 100 MHz board with its own FPGA design |
| HDS242S, HDS242, HDS272, HDS307S | HDS242S_V8, HDS242_V8, HDS272_V8, HDS307S_V8 (V8.8.2) | not tested; older board generation with its own FPGA design |
| HDS272S, **only if its About page shows V8.x** | HDS272_V8 (V8.8.2): the HDS272's file | not tested; see below |

**The HDS272S on V8.** OWON offers no V8 file for the HDS272S. Its files of every other version are the HDS272's
with another model name and nothing else changed, so the page makes the HDS272S file from OWON's HDS272 V8 file.
When you choose that file, the page asks which scope it is for:
- the HDS272 with OpenHDS;
- the HDS272S with OpenHDS;
- the HDS272S with OWON's own firmware and no OpenHDS. This is your way back, because OWON has no file of its own
  for it.

An HDS272S whose About page shows V6.x (or older) refuses these files: it beeps three times, shows "upgrade
error 4" and starts as before, unchanged. A scope only takes files of its own first version number.

**Not supported:**
- **Scopes on older firmware:** HDS2102(S) on V1.x or V2.0.x, and HDS242/272 on V3 to V6. Their program is a
  different, older one, and a scope cannot move to another major version: the version is tied to the board.
- **The HDS272S on V6 or older:** see above.
- **Models not in the table.**

`models.md` beside the patch files lists the exact size and SHA-256 of each OWON file.

## What you need

- **Your scope's current firmware version:** on the About page of the System menu. Its first number must be the
  one in the table (2, 4 or 8). Your scope already runs a version of that line, so it has the right FPGA part.
- **OWON's own update file for your model**, from OWON's download page
  [en.owon.com.cn/download.html](https://en.owon.com.cn/download.html):
  1. Choose *Digital Oscilloscope*, *Handheld Oscilloscope*, *HDS200 & 300 Series*, and then **your model**
     (for example *HDS2202S*). With only the series chosen, nothing shows up. Then open the tab *Latest Firmware*.
     For an HDS272S that shows V8.x, choose *HDS272*: OWON has no HDS272S V8 file, and the page makes yours from
     the HDS272's.
  2. Type the version you want, the one in the table above, as digits without dots in the last box: `251` for
     V2.5.1, `471` for V4.7.1, `882` for V8.8.2. Not the version your scope has now.
  3. Download the entry with your model's name and unpack the zip. The file inside is `Scope.upp`.

  OpenHDS does not contain OWON's firmware: it only works together with OWON's exact file.
- **The patcher page** `OpenHDS_patcher_build<N>.html` from the release, and a web browser (Firefox, Edge or
  Chrome).
- **A USB cable and a charged battery.**

## 1. Bring the scope to OWON's current version first

The patched file replaces the scope's main program and nothing else. The other part of an OWON update, the one for
the scope's signal hardware (its FPGA), stays as it is. So the scope must already run OWON's version from the table.
If its About page shows an older version of the same line (for example V2.3.0), install OWON's own file first, in
the way step 3 describes.

## 2. Make the patched file

1. Open the patcher page in a browser. It works without a network, and no file is sent anywhere.
2. Choose OWON's `Scope.upp` for your model. The page recognises which model's file it is and uses that model's
   patch. For OWON's HDS272 V8 file it asks first whether your scope is the HDS272 or the HDS272S (see above).
3. Save the result. It is also called `Scope.upp`, so save it in another folder.

The page checks OWON's file before it starts and the result when it is done. If it says "Not done", it tells you
what is wrong with the file and makes nothing. A file of a model or version it has no patch for is refused, with
the list of the files it does patch.

Keep OWON's file. You need it to go back.

**With Python instead of a browser:** `python fwpatch.py apply Scope.upp <the .hdspatch file for your model>` writes
`patched/Scope.upp`.

## 3. Put it on the scope

1. **Copy off what you want to keep.** Copy everything you want from the scope's drive. An update empties the
   drive and puts the settings back to their defaults, as any OWON update does.
2. **Arm the update.** Connect the scope to the PC and hold the **System** key for about 4 seconds. The scope shows
   up on the PC as a USB drive and is now set to install an update at its next start.
3. **Copy the file.** Copy the patched `Scope.upp` to the top folder of that drive. The name has to be `Scope.upp`.
4. **Restart.** Eject the drive on the PC, then switch the scope off and on.
5. **Wait.** Leave it alone for about 15 seconds. It installs the file and then starts.

If the scope beeps three times and starts as before, it has refused the file (wrong model, wrong version or a
damaged copy) and has changed nothing.

## 4. Check

Press **System**. With OpenHDS, the menu opens as a list at the side of the screen.

## Safe mode

Hold **Back** while you switch the scope on and keep it down for 10 seconds. OpenHDS then stays off until the scope
is switched off, and the scope behaves as it does with OWON's firmware. Use it if a menu or a key does not work as
it should, and to go back to OWON's firmware.

## Going back to OWON's firmware

Do step 3 with OWON's own `Scope.upp`. If the keys do not respond as they should, start in safe mode first.
For the HDS272S on V8, use the page's third choice for OWON's HDS272 V8 file: OWON's own firmware under the HDS272S
name.

## If the scope stays dark after an install

The main program was not written properly. This cannot be repaired over USB. The program has to be written back
with a debug probe on the scope's SWD pins.

## If you try it on an untested model

Please report what happened, good or bad, as an issue on the project's GitHub page, with the model, the firmware
version from the About page, and what you saw.
