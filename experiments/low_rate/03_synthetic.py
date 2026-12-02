"""Step 2b / 4: a synthetic 512-slot DMX frame, built from what the real captures show, sampled at
1 and 2 samples per bit with a rate error and at every sampling phase, so that the sampling instant
drifts over a whole 22.7 ms frame (the longest real capture is 8 ms).

What is measured and what is assumed
  levels        measured (controller: L -7, H 39 codes, released bus Z 13)
  noise         measured: residuals of real samples around their level, drawn at random per sample
                (controller packets of the hunt_8k captures; the fixture reply of packet_6)
  edge shape    second half measured: hunt_8k_1 is the one capture whose samples sit on the edges; the
                sampling instant creeps along the edge during the packet, which traces the edge from
                57 % to 100 % (equivalent-time sampling). The time scale of that trace is NOT known
                (it depends on the unknown clock difference), and the first half was never seen:
                assumed to be a straight ramp taking a quarter of the edge time Te.
  Te            a parameter: 0.02, 0.1 and 0.3 us (the range the controller's edges can lie in, see the
                write-up), and 1.0 us with +-0.25 us edge jitter and the fixture's noise ("fixture
                like": the RDM responder on this bus shows edges that slow and that irregular)
  frame         break 180 us, mark 20 us (as the controller sends them), start code 0, 512 slots sent
                back to back (44 us), released bus before and after
  rate error    scope sample period long (+) or short (-) by 0, 30, 100, 300 ppm; 20 start phases

Writes results/synthetic.csv and results/synthetic.txt.   Usage: python 03_synthetic.py
"""
import csv
import os
import numpy as np
import lowrate as lr

BIT = 4.0                                          # us
L0, H0, Z0 = -7, 39, 13


def measured_tail():
    """Edge progress against capture time from hunt_8k_1 (falling and rising), 0.565 .. 1."""
    x = lr.load('hunt_8k_1')
    lo, hi = float(L0), float(H0)
    b = (x > 16).astype(int)
    ed = np.nonzero(np.diff(b))[0] + 1
    fall, rise = [], []
    for j in ed:
        if not 4370 < j < 5700:
            continue
        # the sample on the edge is the one of j-1 / j that is further from both levels
        cand = [x[j - 1], x[j]]
        v = min(cand, key=lambda s: abs(s - (lo + hi) / 2))
        if b[j] == 0 and abs(x[j - 2] - hi) <= 5 and abs(x[j + 1] - lo) <= 5:
            fall.append((j - 4375, (hi - v) / (hi - lo)))
        if b[j] == 1 and abs(x[j - 2] - lo) <= 5 and abs(x[j + 1] - hi) <= 5:
            rise.append((j - 4375, (v - lo) / (hi - lo)))

    def smooth(pts):
        pts = np.array(pts, dtype=float)
        ts = np.arange(0, 1301, 130.0)
        out = []
        for t in ts:
            sel = pts[np.abs(pts[:, 0] - t) <= 110]
            out.append(np.median(sel[:, 1]) if len(sel) else np.nan)
        out = np.maximum.accumulate(np.clip(np.array(out), 0, 1))
        return ts, out
    return smooth(fall), smooth(rise)


def edge_functions(te):
    """(tau, fall progress, rise progress) tables; tau in us after the nominal edge instant. The
    measured trace (1300 us of capture time) is mapped onto 0.75 Te for the rising edge, which is at
    100 % after about 950 us of it; the falling edge, slower in its tail, is finished off linearly."""
    (tf_, pf), (tr_, pr) = measured_tail()
    scale = 0.75 * te / 950.0
    tau = np.concatenate(([-1.0, 0.0], 0.25 * te + tf_ * scale, [0.25 * te + 1900 * scale, 100.0]))
    f = np.concatenate(([0.0, 0.0], np.maximum(pf, 0.565), [1.0, 1.0]))
    r = np.concatenate(([0.0, 0.0], np.maximum(pr, 0.565), [1.0, 1.0]))
    f[2] = r[2] = 0.565
    return tau, f, r


def noise_pools():
    """Residuals around the low, high and released levels: controller and fixture."""
    def pool(x, a, b):
        lv = lr.levels2(x)
        seg = x[a:b].astype(float)
        tm = (lv.L + lv.H) / 2.0
        side = seg > tm
        inner = np.ones(len(seg), bool)
        inner[1:] &= side[1:] == side[:-1]
        inner[:-1] &= side[:-1] == side[1:]
        hi = seg[inner & side]
        lo = seg[inner & ~side]
        return lo - np.median(lo), hi - np.median(hi)

    ctl_lo, ctl_hi, ctl_z = [], [], []
    for name in ('hunt_8k_2', 'hunt_8k_s1', 'hunt_8k_1b'):
        x, lv, truth = lr.bus_truth(name, 4)
        ev = [e for e in truth if e[0] in 'BK']
        a, b = ev[0][2], [e for e in ev if e[2] < ev[0][2] + 1500][-1][3]
        lo, hi = pool(x, a, b)
        ctl_lo.append(lo)
        ctl_hi.append(hi)
        z = x[:2500].astype(float)
        ctl_z.append(z - np.median(z))
    x = lr.load('packet_6_noisy_idle')
    fx_lo, fx_hi = pool(x, 1460, 3980)
    z = x[:1100].astype(float)
    return {'controller': (np.concatenate(ctl_lo), np.concatenate(ctl_hi), np.concatenate(ctl_z)),
            'fixture': (fx_lo, fx_hi, z - np.median(z))}


def build_frame(rng):
    """Level per bit (0 low, 1 high, 2 released) and the truth: (value, start bit index) per slot."""
    slots = [0]
    kinds = rng.integers(0, 100, 512)
    ramp = 0
    for k in kinds:
        if k < 40:
            slots.append(int(rng.integers(0, 256)))
        elif k < 70:
            slots.append(0)
        elif k < 85:
            slots.append(int(rng.choice([255, 128, 200, 254])))
        else:
            ramp = (ramp + 7) & 255
            slots.append(ramp)
    lev = [2] * 250 + [1] * 25
    brk = len(lev)
    lev += [0] * 45 + [1] * 5
    starts = []
    for v in slots:
        starts.append(len(lev))
        lev += [0] + [(v >> i) & 1 for i in range(8)] + [1, 1]
    lev += [1] * 50 + [2] * 400
    return np.array(lev), slots, starts, brk


def sample_frame(lev, t, fn, pools, jitter, rng):
    """Sample values at times t (us from the start of bit 0)."""
    tau, pf, pr = fn
    volt = np.array([L0, H0, Z0], dtype=float)
    k = np.floor(t / BIT).astype(np.int64)
    k = np.clip(k, 1, len(lev) - 1)
    jit = rng.uniform(-jitter, jitter, len(lev)) if jitter else np.zeros(len(lev))
    out = np.empty(len(t))
    # the bit the sample is in, or (with a late edge) still the one before
    since = t - (k * BIT + jit[k])
    early = since < 0
    k2 = np.where(early, k - 1, k)
    since = np.where(early, t - (k2 * BIT + jit[k2]), since)
    a, b = volt[lev[k2 - 1]], volt[lev[k2]]
    prog = np.where(b > a, np.interp(since, tau, pr), np.interp(since, tau, pf))
    out = a + (b - a) * prog
    # the edge at the end of the bit may already have begun (early edge)
    nxt = np.clip(k2 + 1, 0, len(lev) - 1)
    ahead = t - (nxt * BIT + jit[nxt])
    c = volt[lev[nxt]]
    prog2 = np.where(c > b, np.interp(ahead, tau, pr), np.interp(ahead, tau, pf))
    out = np.where(ahead > 0, b + (c - b) * prog2, out)
    lo, hi, z = pools
    cur = lev[k2]
    noise = np.where(cur == 0, rng.choice(lo, len(t)), np.where(cur == 1, rng.choice(hi, len(t)), rng.choice(z, len(t))))
    return np.clip(np.rint(out + noise), -128, 127).astype(np.int64)


PROFILES = [('controller Te 0.02 us', 0.02, 0.0, 'controller'),
            ('controller Te 0.1 us', 0.1, 0.0, 'controller'),
            ('controller Te 0.3 us', 0.3, 0.0, 'controller'),
            ('fixture like Te 1.0 us, jitter 0.25 us', 1.0, 0.25, 'fixture')]
PPM = [0, 30, -30, 100, -100, 300, -300]
STRESS = [5000, -5000, 10000, -10000, 20000, -20000]
DECODERS = {2: ['fw2', 'amp2'], 1: ['fw1', 'mid1', 'amp1']}


def decode(name, y):
    if name in ('fw2', 'fw1'):
        lv = lr.levels(y)
        if lv is None:
            return []
        return lr.fw_decode(y, lv.thr_fw, 2) if name == 'fw2' else lr.fw_decode(y, lv.thr_fw, 1, fix1=True)
    lv = lr.levels2(y)
    if lv is None:
        return []
    if name == 'amp2':
        return lr.amp2_decode(y, lv)
    return lr.amp1_decode(y, lv, track=name == 'amp1', slipflag=name == 'amp1')


HEAD = ['profile', 'spb', 'ppm', 'phase_us', 'decoder', 'slots_in_window'] + lr.FIELDS


def main():
    os.makedirs(lr.RESULTS, exist_ok=True)
    rng = np.random.default_rng(20261201)
    pools = noise_pools()
    lev, slots, starts, brk = build_frame(rng)
    truth = [('K', 45, brk * BIT, (brk + 45) * BIT, ''), ('M', 20, (brk + 50) * BIT, (brk + 50) * BIT, '')]
    truth += [('B', v, s * BIT, s * BIT + 43.0, '') for v, s in zip(slots, starts)]
    rows = []
    for pname, te, jitter, noise in PROFILES:
        fn = edge_functions(te)
        for spb in (2, 1):
            ts = BIT / spb
            for ppm in PPM + (STRESS if pname == 'controller Te 0.1 us' else []):
                for ph in np.arange(0, BIT, 0.2 if abs(ppm) <= 300 else 0.8):
                    t = 300.0 + ph + np.arange(8000) * ts * (1 + ppm * 1e-6)
                    y = sample_frame(lev, t, fn, pools[noise], jitter, rng)
                    for d in DECODERS[spb]:
                        r = lr.score(truth, decode(d, y), t, BIT)
                        rows.append([pname, spb, ppm, round(float(ph), 1), d, r['ref']] + [r[k] for k in lr.FIELDS])
        print(pname, 'done', len(rows), flush=True)
    with open(os.path.join(lr.RESULTS, 'synthetic.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(HEAD)
        w.writerows(rows)

    F = {k: HEAD.index(k) for k in HEAD}
    out = []

    def line(label, sel):
        if not sel:
            return
        t = {k: sum(r[F[k]] for r in sel) for k in lr.FIELDS}
        bad = [r[F['wrong_flag']] + r[F['wrong_silent']] + r[F['missing']] for r in sel]
        sil = [r[F['wrong_silent']] + r[F['extra']] for r in sel]
        out.append('  %-22s frames %4d  slots/frame %3d  right %7.3f%%  right+flag %6.3f%%  wrong(flagged) %6.3f%%  '
                   'WRONG SILENT %6.3f%%  missing %6.3f%%  false %d (+%d flagged)  breaks %d/%d  '
                   'frames with no bad slot %5.1f%%  bad slots per frame: mean %.2f median %d worst %d  '
                   'frames with a silent error %5.1f%% (worst %d)'
                   % (label, len(sel), t['ref'] // len(sel), 100.0 * t['right'] / t['ref'],
                      100.0 * t['right_flag'] / t['ref'], 100.0 * t['wrong_flag'] / t['ref'],
                      100.0 * t['wrong_silent'] / t['ref'], 100.0 * t['missing'] / t['ref'], t['extra'],
                      t['extra_flag'], t['brk_found'], t['brk_ref'], 100.0 * sum(b == 0 for b in bad) / len(sel),
                      float(np.mean(bad)), int(np.median(bad)), max(bad), 100.0 * sum(s > 0 for s in sil) / len(sel),
                      max(sil)))

    out.append('Synthetic 512-slot frame (see the header of 03_synthetic.py for what is measured and what assumed)')
    out.append('1 sample per bit: the whole frame (513 slots) is in the 32 ms window; 2 samples per bit: the first ~335 slots (16 ms)')
    for pname, _, _, _ in PROFILES:
        out.append('=' * 100)
        out.append(pname)
        for spb in (2, 1):
            for d in DECODERS[spb]:
                out.append(' %d sample(s) per bit, %s' % (spb, d))
                for a in sorted(set(abs(p) for p in PPM)):
                    line('+-%d ppm' % a, [r for r in rows if r[F['profile']] == pname and r[F['spb']] == spb
                                          and r[F['decoder']] == d and abs(r[F['ppm']]) == a])
                for a in sorted(set(abs(p) for p in STRESS)):
                    line('bit rate off %.1f %%' % (a / 1e4),
                         [r for r in rows if r[F['profile']] == pname and r[F['spb']] == spb
                          and r[F['decoder']] == d and abs(r[F['ppm']]) == a])
    with open(os.path.join(lr.RESULTS, 'synthetic.txt'), 'w') as f:
        f.write('\n'.join(out) + '\n')
    print('\n'.join(out))


if __name__ == '__main__':
    main()
