"""The command strings for the dispatch tests, generated from a tree (scpi_emu.read_tree).

command_set(tree) -> list of (bytes, kind, expectation)
  kind         where the string comes from: leaf / branch / abbrev / star / internal / fixed / random ...
  expectation  None, or ("query" | "set", node index): the string is a well-formed command of at most 35
               characters for that node, so the dispatcher has to arrive at exactly that node's handler
               (0 = a missing handler, which the firmware calls all the same). The harness checks this
               against the dumped tree, independently of comparing the two images.

Nothing here is ever sent to the scope. Many of these strings would crash or damage it.
"""
import random

SEED = 20261201


def short_form(name):
    """The pattern up to its first lower-case letter (HORizontal -> HOR)."""
    for i, c in enumerate(name):
        if c.islower():
            return name[:i]
    return name


def path_forms(names):
    """Spellings of one node path that the firmware's matcher accepts, most canonical first."""
    forms = [":" + ":".join(short_form(n) for n in names),                  # all short
             ":" + ":".join(names),                                         # as written in the tree
             ":" + ":".join(n.upper() for n in names),                      # all long, upper case
             ":" + ":".join(short_form(n).lower() for n in names),          # short, lower case
             ":" + ":".join([names[0].upper()] + [short_form(n) for n in names[1:]])]
    out = []
    for f in forms:
        if f not in out:
            out.append(f)
    return out


def resolve(tree, tokens):
    """The node the firmware's matcher reaches for a list of path tokens, or None. Rule (FUN_0801FEF8, read
    from the code): the token, upper-cased, must equal the name's short form or its first 13 characters
    upper-cased; the first child in list order that matches wins; a token of 14 or more characters is not
    tried here (the lexer cuts it)."""
    idx = 0
    for tok in tokens:
        if not 0 < len(tok) <= 13:
            return None
        up = tok.upper()
        for child in tree["nodes"][idx]["children"]:
            name = tree["nodes"][child]["name"]
            if up in (short_form(name), name.upper()[:13]):
                idx = child
                break
        else:
            return None
    return idx or None


def command_set(tree):
    rnd = random.Random(SEED)
    nodes = tree["nodes"]
    cmds = []
    add = lambda text, kind, expect=None: cmds.append(
        (text if isinstance(text, bytes) else text.encode("latin-1"), kind, expect))

    def names_of(idx):
        out = []
        while idx:
            out.append(nodes[idx]["name"])
            idx = nodes[idx]["parent"]
        return out[::-1]

    vocab = sorted({n["name"] for i, n in nodes.items() if i})
    for idx in sorted(nodes):
        if idx == 0:
            continue
        names = names_of(idx)
        kind = "branch" if nodes[idx]["children"] else "leaf"
        for fi, p in enumerate(path_forms(names)):
            hit = resolve(tree, p[1:].split(":"))                 # (a later sibling can be shadowed by an earlier one)
            exp = lambda mode, text: (mode, hit) if hit and 3 <= len(text) <= 35 else None
            for text, mode in ((p + "?", "query"), (p + " 1", "set"), (p + " ON", "set"), (p + "? 1", "query"),
                               (p + " 0.5mV", "set")):
                add(text, kind, exp(mode, text))
            if fi < 2:
                add(p, kind)                                      # no argument, no '?': syntax error
                add(p + " ", kind)                                # empty argument
                add(p + " ?", kind)
                add(p + "  1", kind)                              # two blanks before the argument
                add(p + " " + "9" * (35 - len(p) - 1), kind,      # argument up to the 35-character limit
                    exp("set", p + " " + "9" * (35 - len(p) - 1)) if len(p) < 34 else None)
                add(p + " " + "A" * 40, kind)                     # overlong
                add(p + ":", kind)
                add(p + ":?", kind)
                add(p + ":BOGUS?", kind)
                add(p + ":BOGUS 1", kind)
                add(p + ":" + rnd.choice(vocab) + "?", kind)      # a real name at the wrong place (or a child)
                add(p + ":" + rnd.choice(vocab) + " 1", kind)
                add(p + "X?", kind)                               # name with one letter too many
                add(p[:-1] + "?", kind)                           # name cut by one letter
                add(p[1:] + "?", kind)                            # leading ':' missing
                add("::" + p[1:] + "?", kind)
                add(p + "?\r\n", kind)
                add(p.replace(":", " :") + "?", kind)
        # an abbreviation between the short and the long form must not match (HORI)
        last = names[-1]
        sf = short_form(last)
        if len(sf) + 1 < len(last):
            mid = ":" + ":".join([short_form(n) for n in names[:-1]] + [last[:len(sf) + 1].upper()])
            add(mid + "?", "abbrev")
            add(mid + " 1", "abbrev")

    # commands that do not go through the tree
    for text in ("*IDN?", "*IDN", "*idn?", "*RST", "*RST?", "*ODN?", "*ODN", "*XYZ?", "*", "*?", "**IDN?", "*IDNxyz",
                 "*STARTDEBUGTXT", "end", "END", "end ", "endx", " end"):
        add(text, "star")
    for text in (":INTernal:SOFTWARERESET 1", ":INT:SOFTWARERESET?", ":INTernal:TXT?", ":INTernal:COLOR:1 5",
                 ":INTERNAL?", ":INTernal", ":INT 1", ":INTernal:BOGUS 1", ":internal:color:13 ffff"):
        add(text, "internal")
    # garbage, limits of the lexer and of the queue
    fixed = ["", " ", "?", ":", "::", ":::", ":::::::", ": ", ":?", ": ?", "? ?", "   ", ":a", ":ab", ":abc", "abc",
             ":CH4:DISPlay?", ":CH9?", ":CH1:DISP?", ":CH1:DISPlay??", ":CH1:DISPlay?:", ":CH1::DISPlay?",
             ":A:B:C:D:E:F?", ":A:B:C:D:E:F:G?", ":A:B:C:D:E:F:G:H?", ":CH1:CH1:CH1:CH1:CH1:CH1:CH1?",
             ":" + "A" * 12 + "?", ":" + "A" * 13 + "?", ":" + "A" * 14 + "?", ":" + "A" * 19 + "?",
             ":" + "A" * 20 + "?", ":" + "A" * 25 + "?", ":" + "A" * 33 + "?", ":" + "A" * 34 + "?",
             ":" + "A" * 35 + "?", ":" + "A" * 43 + "?", ":" + "A" * 44 + "?", ":" + "A" * 100, ":" + "A" * 250,
             ":AUTOCALIBRATION 1", ":AUTocalibration 1", ":AUT 1", ":AUT?",
             ":CH1:DISPlay {", ":CH1:DISPlay |~", "{:CH1:DISPlay?}", ":CH1:DISP\x7flay?", ":CH1:DISPlay \xb5V",
             ":CH1:DISPlay\t1", "\x01\x02\x03\x04", ":CH1:DISPlay? #", "#", ":DATa:WAVe:SCReen:CH1? #9000000300",
             ":123?", ":1:2:3?", ":CH1:PROBe:UNIT V", ":CH1:PROBe:UNIT?", ":ch1:probe:unit v",
             ":TRIGger:SINGle:SWEep NORMal", ":TRIGger:SINGle:EDGe:LEVel 0.8V", ":TRIG:SING:EDG:LEV?",
             ":TRIGger:SINGle:EDGe:SOURce:CH1?", ":MEAS?", ":MEASurement:CH1:MAX?", ":MEASUREMENT:CH2:NWIDTH?",
             ":HORI:SCALe?", ":HORIzontal:SCALe 20us", ":HORizontal:SCALe 2.0ms", ":DMM:CONFigure:VOLTage AC",
             ":FUNCtion SINe", ":FUNC?", ":RUNNing?", ":RUN?", ":RUNN RUN", ":PRACTISE:KEYSET 18",
             ":DOWNload:STARt?", ":DOWNload:TXT ON", ":SERial 123", ":SECurity ON", ":VIDEO 01,0000", ":VOLFULL 1,2",
             ":DECode?", ":DECode status", ":SNAP?", ":MEMory?", ":MEMory 0 100", ":DEC?", ":MEM CH2"]
    for text in fixed:
        add(text, "fixed")
    seps = ["?", " 1", "", " x y", "? 1", " ON", ":"]
    for _ in range(1500):                                         # real names in random places
        n = rnd.randint(1, 7)
        toks = []
        for _ in range(n):
            w = rnd.choice(vocab)
            toks.append(rnd.choice((w, short_form(w), w.upper(), short_form(w).lower(), w.lower())))
        add(rnd.choice((":", ":", ":", "", "::")) + ":".join(toks) + rnd.choice(seps), "random names")
    alphabet = "".join(chr(c) for c in range(0x20, 0x7B))
    for _ in range(1500):                                         # random characters the lexer accepts
        n = rnd.randint(1, 40)
        body = "".join(rnd.choice(alphabet) for _ in range(n))
        add(rnd.choice((":", ":", "*", "")) + body, "random text")
    for _ in range(600):                                          # random bytes 0x01..0xFF
        n = rnd.randint(1, 60)
        add(bytes(rnd.randint(1, 255) for _ in range(n)), "random bytes")
    return cmds
