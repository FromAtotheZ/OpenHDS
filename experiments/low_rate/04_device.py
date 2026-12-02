"""Real captures taken on the scope at 1 MSa/s, 500 kSa/s and 250 kSa/s (experiments/low_rate/device).

A. gen_dmx_inverted_*: the scope's generator playing a known frame (break 176 us, mark 12 us, start
   code 0, slots 1..180 = slot number, 44 us each, every 8192 us), inverted polarity, generator and
   sampling from the same clock: no rate error, one fixed sampling phase per capture. Scored against
   the known content from the first complete break on (slots before it cannot be framed by any UART
   decoder when slots follow each other without a gap) up to 32 samples before the end.
   Also: the 1 MSa/s captures decimated by 2 and by 4 (all phases), and what the samples next to the
   edges look like.
B. live RS-485 bus, RDM: bus_rdm_500k_*.bin (2 samples per bit) and bus_probe_burst_250k_*.bin
   (1 sample per bit). Content not known: the RDM checksum is the only check. Two counts: messages
   the packet rules of fw/packets.c would show (break, CC ...), and messages with a right checksum
   found anywhere in the decoded byte stream (the bytes are right even if the break was missed or
   lies before the start of the record).
   (The 1 MSa/s live captures bus_rdm_1M_* are scored in 02_emulated.py as the group NEW.)

Files named bus_A_* and bus_probe_trig_* are not bus data and are not read.
Writes results/device.txt.   Usage: python 04_device.py
"""
import glob
import os
import numpy as np
import lowrate as lr

RATE = {'1M': 4, '500k': 2, '250k': 1}


def decoders(n, x, fine=False):
    lv_fw = lr.levels(x)
    lv = lr.levels2(x)
    if lv is None and fine:
        lv = lr.levels_fine(x)
    out = []
    if n == 4:
        if lv_fw:
            out.append(('fw (as on the scope)', lr.fw_decode(x, lv_fw.thr_fw, 4, band=lv_fw.band, minrun=2)))
            out.append(('gold', lr.gold_decode(x, lv_fw, 4)))
    elif n == 2:
        if lv_fw:
            out.append(('fw2', lr.fw_decode(x, lv_fw.thr_fw, 2)))
        if lv:
            out.append(('amp2', lr.amp2_decode(x, lv)))
    else:
        if lv_fw:
            out.append(('fw unchanged', lr.fw_decode(x, lv_fw.thr_fw, 1)))
            out.append(('fw1', lr.fw_decode(x, lv_fw.thr_fw, 1, fix1=True)))
        if lv:
            out.append(('mid1', lr.amp1_decode(x, lv, track=False, slipflag=False)))
            out.append(('amp1', lr.amp1_decode(x, lv)))
    return lv_fw, lv, out


def rdm_anywhere(ev):
    """RDM messages with a right checksum anywhere in the byte stream (CC 01 length ...), whether or
    not a break was seen in front of them. Returns the messages as tuples of bytes."""
    b = [e[1] for e in ev if e[0] in 'BX']
    out, i = [], 0
    while i + 26 <= len(b):
        if b[i] == 0xCC and b[i + 1] == 0x01 and b[i + 2] >= 24 and i + b[i + 2] + 2 <= len(b):
            ln = b[i + 2]
            if (sum(b[i:i + ln]) & 0xFFFF) == (b[i + ln] << 8 | b[i + ln + 1]):
                out.append(tuple(b[i:i + ln + 2]))
                i += ln + 2
                continue
        i += 1
    return out


def edge_stats(x, lv):
    """Samples away from both levels, and how far the first sample after an edge is from settled."""
    sw = lv.H - lv.L
    mid = int(np.sum((x > lv.L + 0.25 * sw) & (x < lv.H - 0.25 * sw)))
    hi = x > (lv.L + lv.H) / 2.0
    d = np.diff(hi.astype(np.int8))
    r = np.nonzero(d == 1)[0] + 1
    f = np.nonzero(d == -1)[0] + 1
    r = r[(r > 2) & (r < len(x) - 3)]
    f = f[(f > 2) & (f < len(x) - 3)]
    hs, ls = np.median(x[hi]), np.median(x[~hi])
    return mid, float(np.mean(x[r]) - hs), float(np.mean(x[f]) - ls), len(r) + len(f)


def main():
    os.makedirs(lr.RESULTS, exist_ok=True)
    out = []

    def p(s=''):
        out.append(s)
        print(s)

    def fmt(r):
        return ' '.join('%s=%d' % (k, r[k]) for k in lr.FIELDS if r[k]) or 'nothing decoded'

    p('A. Generator captures (known content, inverted line, no rate error)')
    p('   scored from the first complete break to 32 samples before the end of the record')
    totals = {}
    for f in sorted(glob.glob(os.path.join(lr.DEVICE, 'gen_dmx_inverted_*.bin'))):
        base = os.path.basename(f)
        n = RATE[base.split('_')[3]]
        ts = 4.0 / n
        x = -lr.load(f, 0)
        lv, truth = lr.device_truth(x, ts)
        if truth is None:
            p('%s: no complete break in the capture, skipped' % base)
            continue
        t0 = min(e[2] for e in truth if e[0] == 'K' and e[2] >= 0)
        t_hi = (len(x) - lr.DEV_TAIL) * ts
        pos = np.arange(len(x)) * ts
        mid, dr, df, ne = edge_stats(x, lr.levels2(x))
        p('%-32s %d sample(s)/bit  %s  edges %d  samples in the middle half of the swing: %d  '
          'first sample after a rising / falling edge is %+.1f / %+.1f codes from the settled level'
          % (base, n, lr.levels2(x), ne, mid, dr, df))
        for name, ev in decoders(n, x)[2]:
            r = lr.score(truth, ev, pos, 4.0, t_lo=t0 - 8.0, t_hi=t_hi)
            lr.add(totals.setdefault((n, 'as captured', name), {}), r)
            p('      %-22s %s' % (name, fmt(r)))
        if n == 4:                                  # the same record, every 2nd / 4th sample
            for m in (2, 1):
                for ph in range(4 // m):
                    y = x[ph::4 // m]
                    pos2 = (ph + np.arange(len(y)) * (4 // m)) * ts
                    for name, ev in decoders(m, y)[2]:
                        r = lr.score(truth, ev, pos2, 4.0, t_lo=t0 - 8.0, t_hi=t_hi)
                        lr.add(totals.setdefault((m, 'decimated from 1 MSa/s', name), {}), r)
    p()
    p('   totals')
    for (n, how, name), r in sorted(totals.items(), key=lambda kv: (-kv[0][0], kv[0][1], kv[0][2])):
        p('   %d sample(s)/bit, %-22s %-22s %s' % (n, how, name, fmt(r)))

    p()
    p('B. Live bus (RDM), content not known: packets and RDM checksums per decoder')
    for pat, n in (('bus_rdm_500k_*.bin', 2), ('bus_probe_burst_250k_*.bin', 1)):
        for f in sorted(glob.glob(os.path.join(lr.DEVICE, pat))):
            x = lr.load(f, lr.DEV_TAIL)
            lv_fw, lv, decs = decoders(n, x, fine=True)
            how = 'peaks' if lr.levels2(x) else 'fine histogram' if lv else 'none'
            p('%-30s %d sample(s)/bit  firmware levels: %s  amplitude decoders (%s): %s  min %d max %d'
              % (os.path.basename(f), n, lv_fw, how, lv, x.min(), x.max()))
            for name, ev in decs:
                pk = lr.packets(ev)
                cs = [lr.rdm_cs(q) for q in pk]
                nb = sum(e[0] == 'B' for e in ev)
                nx = sum(e[0] == 'X' for e in ev)
                nw = sum(e[0] == 'B' and e[4] != '' for e in ev)
                desc = []
                for q, c in zip(pk, cs):
                    b = q['bytes']
                    kind = 'RDM' if q['brk'] and b[:1] == [0xCC] else ('BRK+' if q['brk'] else 'no-BRK ')
                    desc.append('%s%d bytes%s' % (kind + ' ' if kind == 'RDM' else kind, len(b),
                                                  {1: ' cs OK', 0: ' cs BAD', -1: ''}[c]))
                p('      %-14s bytes %3d (+%d framing errors, %d flagged)  breaks %d  RDM cs OK %d, BAD %d   [%s]'
                  % (name, nb, nx, nw, sum(e[0] == 'K' for e in ev), cs.count(1), cs.count(0), '; '.join(desc)[:260]))
            ok = {name: rdm_anywhere(ev) for name, ev in decs}
            allok = set().union(*[set(v) for v in ok.values()]) if ok else set()
            p('      RDM messages with a right checksum anywhere in the byte stream (break seen or not): '
              + ', '.join('%s %d' % (k, len(v)) for k, v in ok.items()))
            for m in sorted(allok, key=len):
                p('         %d bytes  %s  by %s' % (len(m), ' '.join('%02X' % v for v in m[:26]) + (' ...' if len(m) > 26 else ''),
                                                  '+'.join(k for k, v in ok.items() if m in v)))
    with open(os.path.join(lr.RESULTS, 'device.txt'), 'w') as f:
        f.write('\n'.join(out) + '\n')


if __name__ == '__main__':
    main()
