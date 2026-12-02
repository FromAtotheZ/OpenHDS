import pickle, re, collections
sc = pickle.load(open("scan.pkl","rb")); result, rec, func_of = sc["result"], sc["rec"], sc["func_of"]
# 1. get_buffer callers by argument
by = collections.defaultdict(set)
for f,(body,events,msp) in result.items():
    for a,evs in events.items():
        for e in evs:
            if e[0] in ("call","tail") and e[1] == 0x0802eb2c:
                by[e[2][0] if isinstance(e[2][0], int) else "?"].add(f)
for k,v in by.items(): print("get_buffer(%s): %d callers" % (k, len(v)), " ".join(f"{x:07x}" for x in sorted(v)) if len(v) < 60 else "")
# 2. functions with the fb geometry constants
pat = collections.defaultdict(set)
for a,(mn,ops) in rec.items():
    f = func_of.get(a)
    for name, rx in (("160", r"#160\b"), ("38400", r"#38400\b"), ("19200", r"#19200\b"), ("320", r"#320\b"), ("240", r"#240\b"), ("0x4b00", r"#19200\b")):
        if re.search(rx, ops): pat[name].add(f)
for k,v in pat.items(): print(k, len(v), " ".join(f"{x:07x}" for x in sorted(v))[:900])
