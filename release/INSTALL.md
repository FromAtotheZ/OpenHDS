# Installing the patched firmware on an OWON HDS2202S

This is an unofficial change to the scope's firmware. It does not come from OWON and OWON does not support it.

**Read this first.** The patch has been installed on one scope so far. If an install goes wrong, the scope can
stay dark, and there is then no way to repair it over USB: it has to be opened and its program written back with
a debug probe (SWD). Install it only if you accept that risk. There is no warranty of any kind.

## What you need

- An OWON HDS2202S that runs OWON's firmware **V2.5.1**. The version is on the About page of the System menu.
- OWON's own update file for that version, from OWON: `Scope.upp`, 1,201,321 bytes,
  SHA-256 `b9e43a92cac33164d4affb9817406eafe28b4de599d1bfce6d4484150a42d0d7`.
  The patch does not contain OWON's firmware. It only works together with this exact file.
- The patcher page, `HDS2202S_LS_V2.5.1_build28935677_patcher.html`, and a web browser.
- A USB cable and a charged battery.

## 1. Bring the scope to OWON's V2.5.1 first

The patched file replaces the scope's main program and nothing else. The other part of an OWON update, the
one for the scope's signal hardware, must already be that of V2.5.1. If the About page shows an older version,
install OWON's own V2.5.1 file first, in the way step 3 describes.

## 2. Make the patched file

1. Open the patcher page in a browser. It works without a network, and no file is sent anywhere.
2. Choose OWON's `Scope.upp`.
3. Save the result. It is also called `Scope.upp`, so save it in another folder.

The page checks OWON's file before it starts and the result when it is done. If it says "Not done", it tells
you what is wrong with the file and makes nothing.

Keep OWON's file. You need it to go back.

With Python in place of a browser: `python fwpatch.py apply Scope.upp HDS2202S_LS_V2.5.1_build28935677.hdspatch`
writes `patched/Scope.upp`.

## 3. Put it on the scope

1. Copy what you want to keep off the scope's drive. An update empties the drive and puts the settings back to
   their defaults, as any OWON update does.
2. Connect the scope to the PC and hold the **System** key for about 4 seconds. The scope shows up on the PC
   as a USB drive and is now set to install an update at its next start.
3. Copy the patched `Scope.upp` to the top folder of that drive. The name has to be `Scope.upp`.
4. Eject the drive on the PC, then switch the scope off and on.
5. Leave it alone for about 15 seconds. It installs the file and then starts.

If the scope beeps three times and starts as before, it has refused the file (wrong model, wrong version or a
damaged copy) and has changed nothing.

## 4. Check

Press **System**. With the patch, the menu opens as a list at the side of the screen.

## Safe mode

Hold **Back** while you switch the scope on and keep it down for 10 seconds. The patch then stays off until the
scope is switched off, and the scope behaves as it does with OWON's firmware. Use it if a menu or a key does not
work as it should.

## Going back to OWON's firmware

Do step 3 with OWON's own `Scope.upp`. If the keys do not respond as they should, start in safe mode first.

## If the scope stays dark after an install

The main program was not written properly. This cannot be repaired over USB. The program has to be written
back with a debug probe on the scope's SWD pins.
