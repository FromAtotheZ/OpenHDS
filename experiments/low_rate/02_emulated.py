"""Step 2-4: slower captures emulated from the real 1 MSa/s / 1.25 MSa/s bus captures, decoded by
every decoder and scored against the full-rate reference.

Emulation kinds
  dec  every 2nd / 4th (5th) stored sample, all integer phases: real sample values at real instants,
       with the real (unknown, small) rate difference between scope and transmitter
  zoh  resampled at a fractional phase and a rate error, each sample = the nearest stored sample
       (edges stay as sharp as stored)
  lin  the same positions with linear interpolation between stored samples (every stored edge becomes
       a ramp one stored sample long: 1 us or 0.8 us; NOT what the scope's front end does on a sharp
       edge, see the write-up)

Decoders
  2 samples/bit: fw2  = fw/decoder.c ported, unchanged, firmware threshold, told 2.0 samples per bit
                 amp2 = lowrate.amp2_decode
  1 sample/bit:  fw1  = fw/decoder.c ported with the one change it needs to run at all at 1.0
                 mid1 = lowrate.amp1_decode(track=False, slipflag=False): mid-level threshold + framing
                 amp1 = lowrate.amp1_decode

Writes results/emulated.csv (one row per capture, condition and decoder) and results/emulated.txt.
Usage: python 02_emulated.py [tune|hold|new|all]      (default all)
TUNE: captures the decoders were developed on; HOLD: kept aside; NEW: live-bus captures taken on the
device after the decoders were frozen (experiments/low_rate/device/bus_rdm_1M_*.bin).
"""
import csv
import os
import sys
import time
import numpy as np
import lowrate as lr

PPM = [0, 100, -100, 300, -300]
STRESS = [1000, -1000, 5000, -5000, 10000, -10000, 20000, -20000]
DECODERS = {2: ['fw2', 'amp2'], 1: ['fw1', 'mid1', 'amp1']}


def decode(name, y):
    if name == 'fw2':
        lv = lr.levels(y)
        return lr.fw_decode(y, lv.thr_fw, 2) if lv else []
    if name == 'fw1':
        lv = lr.levels(y)
        return lr.fw_decode(y, lv.thr_fw, 1, fix1=True) if lv else []
    lv = lr.levels2(y)
    if lv is None:
        return []
    if name == 'amp2':
        return lr.amp2_decode(y, lv)
    if name == 'mid1':
        return lr.amp1_decode(y, lv, track=False, slipflag=False)
    return lr.amp1_decode(y, lv)


def conditions(spb_full, n):
    """(kind, ppm, phase) for n samples per bit from a capture with spb_full samples per bit."""
    step = spb_full / n
    out = []
    if step == int(step):
        out += [('dec', 0, float(p)) for p in range(int(step))]
    phases = [round(p, 1) for p in np.arange(0, step - 1e-9, 0.1)]
    for kind in ('zoh', 'lin'):
        out += [(kind, ppm, p) for ppm in PPM for p in phases]
        out += [(kind, ppm, p) for ppm in STRESS for p in phases[::5]]
    return step, out


def run(sets):
    os.makedirs(lr.RESULTS, exist_ok=True)
    rows = []
    t0 = time.time()
    for group, caps in sets:
        for name, spb in caps:
            x, lv, truth = lr.bus_truth(name, spb)
            for n in (2, 1):
                step, conds = conditions(spb, n)
                for kind, ppm, ph in conds:
                    if kind == 'dec':
                        y, pos = lr.emulate(x, step, ph, 0, 'zoh')
                    else:
                        y, pos = lr.emulate(x, step, ph, ppm, kind)
                    for d in DECODERS[n]:
                        r = lr.score(truth, decode(d, y), pos, spb)
                        rows.append([group, name, n, kind, ppm, ph, d] + [r[k] for k in lr.FIELDS])
            print('%s %-24s done, %d rows, %.0f s' % (group, name, len(rows), time.time() - t0), flush=True)
    return rows


HEAD = ['set', 'capture', 'spb', 'kind', 'ppm', 'phase', 'decoder'] + lr.FIELDS


def summarise(rows, out):
    def p(s=''):
        out.append(s)

    F = {k: HEAD.index(k) for k in HEAD}

    def tot(sel):
        t = dict.fromkeys(lr.FIELDS, 0)
        n = 0
        worst = (0.0, None)
        clean = 0
        for r in sel:
            n += 1
            for k in lr.FIELDS:
                t[k] += r[F[k]]
            bad = r[F['wrong_flag']] + r[F['wrong_silent']] + r[F['missing']]
            if bad == 0 and r[F['extra']] == 0:
                clean += 1
            frac = bad / max(r[F['ref']], 1)
            if frac > worst[0]:
                worst = (frac, r)
        return t, n, worst, clean

    def line(label, sel):
        t, n, worst, clean = tot(sel)
        if not n or not t['ref']:
            return
        bad = t['wrong_flag'] + t['wrong_silent'] + t['missing']
        w = worst[1]
        wtxt = '-' if w is None else '%.0f%% (%s %s ph %.1f ppm %d)' % (
            100 * worst[0], w[F['capture']], w[F['kind']], w[F['phase']], w[F['ppm']])
        p('  %-34s runs %5d  bytes %7d  right %6.2f%%  right+flag %5.2f%%  wrong(flagged) %5.2f%%  '
          'WRONG SILENT %5.2f%%  missing %5.2f%%  false bytes %d (+%d flagged)  breaks %d/%d (+%d false)  '
          'RDM ok %d/%d (cs ok but wrong: %d)  clean runs %5.1f%%  worst run %s'
          % (label, n, t['ref'], 100.0 * t['right'] / t['ref'], 100.0 * t['right_flag'] / t['ref'],
             100.0 * t['wrong_flag'] / t['ref'], 100.0 * t['wrong_silent'] / t['ref'],
             100.0 * t['missing'] / t['ref'], t['extra'], t['extra_flag'], t['brk_found'], t['brk_ref'],
             t['brk_extra'], t['rdm_ok'], t['rdm_ref'], t['rdm_ok_wrong'], 100.0 * clean / n, wtxt))
        return bad

    main = [r for r in rows if abs(r[F['ppm']]) <= 300]
    for group in sorted(set(r[F['set']] for r in rows), reverse=True):
        g = [r for r in main if r[F['set']] == group]
        p('=' * 100)
        p('%s captures, rate error up to +-300 ppm' % group)
        for n in (2, 1):
            for kind in ('dec', 'zoh', 'lin'):
                p(' %d sample(s) per bit, emulation %s' % (n, kind))
                for d in DECODERS[n]:
                    line(d, [r for r in g if r[F['spb']] == n and r[F['kind']] == kind and r[F['decoder']] == d])
        p(' by capture type (zoh + lin + dec together)')
        for n in (2, 1):
            for d in DECODERS[n]:
                for label, test in (('all but packet_6', lambda c: c != 'packet_6_noisy_idle'),
                                    ('fixture reply (packet_6)', lambda c: c == 'packet_6_noisy_idle')):
                    line('%d spb %s %s' % (n, d, label),
                         [r for r in g if r[F['spb']] == n and r[F['decoder']] == d and test(r[F['capture']])])
        p(' by rate error (zoh and lin), best amplitude decoder')
        for n, d in ((2, 'amp2'), (1, 'amp1')):
            for kind in ('zoh', 'lin'):
                for ppm in sorted(set(PPM)):
                    line('%d spb %s %s %+d ppm' % (n, d, kind, ppm),
                         [r for r in g if r[F['spb']] == n and r[F['decoder']] == d and r[F['kind']] == kind
                          and r[F['ppm']] == ppm])
        p(' by start phase, 1 sample per bit, amp1 and mid1, controller captures at 1 MSa/s (phase in stored samples, 4 = one bit)')
        for kind in ('zoh', 'lin'):
            for d in ('mid1', 'amp1'):
                parts = []
                for ph in [round(v, 1) for v in np.arange(0, 4, 0.1)]:
                    sel = [r for r in g if r[F['spb']] == 1 and r[F['decoder']] == d and r[F['kind']] == kind
                           and r[F['phase']] == ph and not r[F['capture']].startswith('packet')]
                    t, nn, _, _ = tot(sel)
                    if nn and t['ref']:
                        parts.append('%.1f:%.1f' % (ph, 100.0 * (t['wrong_flag'] + t['wrong_silent'] + t['missing']) / t['ref']))
                p('  %s %s %% bad bytes by phase: %s' % (kind, d, ' '.join(parts)))
    p('=' * 100)
    p('Stress: transmitter bit rate off by 0.1 % .. 2 % (DMX512 allows 2 %), all captures, zoh and lin')
    for n in (2, 1):
        for d in DECODERS[n]:
            for ppm in sorted(set(abs(v) for v in STRESS)):
                line('%d spb %s +-%.1f %%' % (n, d, ppm / 1e4),
                     [r for r in rows if r[F['spb']] == n and r[F['decoder']] == d and abs(r[F['ppm']]) == ppm])


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else 'all'
    sets = [(g, c) for g, c in (('TUNE', lr.TUNE), ('HOLD', lr.HOLD), ('NEW', lr.NEW))
            if which in ('all', g.lower())]
    rows = run(sets)
    tag = '' if which == 'all' else '_' + which
    with open(os.path.join(lr.RESULTS, 'emulated%s.csv' % tag), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(HEAD)
        w.writerows(rows)
    out = []
    summarise(rows, out)
    with open(os.path.join(lr.RESULTS, 'emulated%s.txt' % tag), 'w') as f:
        f.write('\n'.join(out) + '\n')
    print('\n'.join(out))


if __name__ == '__main__':
    main()
