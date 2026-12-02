"""Step 1: reference decode of every real bus capture at full rate (TUNE, HOLD: fw/test/data;
NEW: device/bus_rdm_1M_*.bin and bus_probe_hunt_hit_1M.bin).

  - the firmware's C decoder (ref_decode.exe built from ref_decode.c + fw/decoder.c), the way the
    scope runs it (slicer) and the way fw/test runs it (plain)
  - the Python port of that decoder (must give the same events: checks the port)
  - the full-rate reference decoder of this experiment (lowrate.gold_decode)
and the RDM checksum of every complete message as an independent check.

Writes results/reference.txt.   Usage: python 01_reference.py
"""
import os
import subprocess
import sys
import lowrate as lr

EXE = os.path.join(lr.SCRATCH, 'ref_decode.exe')


def c_ref(path, *opts):
    out = subprocess.run([EXE, *opts, path], capture_output=True, text=True).stdout.splitlines()
    head, ev = out[0], []
    for ln in out[1:]:
        _, ty, v, a, b = ln.split()
        ev.append((ty, int(v, 16) if ty in 'BX' else int(v), int(a), int(b), ''))
    return head, ev


def same(a, b):
    return [(e[0], e[1]) for e in a] == [(e[0], e[1]) for e in b]


def bytes_of(ev):
    return [(e[0], e[1]) for e in ev if e[0] in 'BX']


def main():
    os.makedirs(lr.RESULTS, exist_ok=True)
    out = []

    def p(s=''):
        out.append(s)
        print(s)

    tot = {'caps': 0, 'gold_B': 0, 'gold_X': 0, 'fw_same': 0, 'plain_same': 0, 'port_ok': 0,
           'rdm_ok': 0, 'rdm_bad': 0, 'rdm_cut': 0}
    p('Reference decode at full rate (last %d samples of the fw/test/data files ignored, %d of the device files)' % (lr.BAD_TAIL, lr.DEV_TAIL))
    p('C fw  = fw/decoder.c behind the slicer, as on the scope;  C plain = without slicer, as in fw/test')
    p('gold  = lowrate.gold_decode (mean of the middle samples of each bit against (L + H) / 2)')
    p()
    for group, caps in (('TUNE', lr.TUNE), ('HOLD', lr.HOLD), ('NEW', lr.NEW)):
        for name, spb in caps:
            dev = os.path.exists(os.path.join(lr.DEVICE, name + '.bin'))
            path = os.path.join(lr.DEVICE if dev else lr.DATA, name + '.bin')
            cut = lr.DEV_TAIL if dev else lr.BAD_TAIL
            x = lr.load(path, cut)
            lv = lr.levels(x)
            head, cfw = c_ref(path, '-cut', str(cut))
            _, cpl = c_ref(path, '-plain', '-cut', str(cut))
            band = lv.band
            pfw = lr.fw_decode(x, lv.thr_fw, spb, band=band, minrun=max(int(spb * 256) >> 10, 2))
            ppl = lr.fw_decode(x, lv.thr_fw, spb)
            port_ok = same(pfw, cfw) and same(ppl, cpl) and \
                [e[2:4] for e in pfw] == [e[2:4] for e in cfw]
            gold = lr.gold_decode(x, lv, spb)
            pk = lr.packets(gold)
            cs = [lr.rdm_cs(q) for q in pk]
            tot['caps'] += 1
            tot['gold_B'] += sum(e[0] == 'B' for e in gold)
            tot['gold_X'] += sum(e[0] == 'X' for e in gold)
            tot['fw_same'] += bytes_of(gold) == bytes_of(cfw)
            tot['plain_same'] += bytes_of(gold) == bytes_of(cpl)
            tot['port_ok'] += port_ok
            tot['rdm_ok'] += cs.count(1)
            tot['rdm_bad'] += cs.count(0)
            tot['rdm_cut'] += sum(1 for q, c in zip(pk, cs) if c == -1 and q['brk'] and q['bytes'][:1] == [0xCC])
            p('%s %-24s %d spb  n=%d  %s  port %s' % (group, name, spb, len(x), lv, 'OK' if port_ok else 'DIFFERS'))
            p('   gold : %s' % lr.fmt_ev(gold))
            if bytes_of(gold) != bytes_of(cfw):
                p('   C fw : %s' % lr.fmt_ev(cfw))
            if bytes_of(gold) != bytes_of(cpl):
                p('   C pl : %s' % lr.fmt_ev(cpl))
            p('   packets: ' + ', '.join(
                '%s%d bytes cs %s' % ('BRK+' if q['brk'] else '', len(q['bytes']),
                                      {1: 'OK', 0: 'BAD', -1: 'n/a'}[c]) for q, c in zip(pk, cs)))
    p()
    p('captures %(caps)d; gold bytes %(gold_B)d (+%(gold_X)d with framing error); '
      'same bytes as C fw in %(fw_same)d captures, as C plain in %(plain_same)d; '
      'Python port equal to C in %(port_ok)d' % tot)
    p('RDM messages under gold: checksum OK %(rdm_ok)d, BAD %(rdm_bad)d, cut off / incomplete %(rdm_cut)d' % tot)
    with open(os.path.join(lr.RESULTS, 'reference.txt'), 'w') as f:
        f.write('\n'.join(out) + '\n')


if __name__ == '__main__':
    sys.exit(main())
