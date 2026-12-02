"""Put the presets (themes/*.json) and the preview screens (screens.json, from compose.py) into the page.

    python -B inject.py         rewrites the two data blocks of tools/theme_editor.html, nothing else
"""
import json, os, re
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))          # the project folder, two levels up
PAGE = os.path.join(ROOT, "tools", "theme_editor.html")
ORDER = ["stock", "matrix", "synthwave", "vaporwave", "game-boy", "graphite", "midnight", "ember", "signal",
         "high-contrast", "amber-terminal", "ice", "lava", "cyberpunk", "royal"]
presets = [json.load(open(os.path.join(ROOT, "themes", n + ".json"), encoding="utf-8")) for n in ORDER]
screens = json.load(open(os.path.join(HERE, "screens.json"), encoding="ascii"))
p_text = "[\n" + ",\n".join(json.dumps(p) for p in presets) + "\n]"
s_text = ("{\n" + ",\n".join(json.dumps(k) + ": " + json.dumps(screens[k]) for k in ("scope", "side", "full", "test")) + "\n}")
html = open(PAGE, encoding="utf-8").read()
def put(html, ident, text):
    pat = re.compile(r'(<script type="application/json" id="%s">)(.*?)(</script>)' % ident, re.S)
    assert len(pat.findall(html)) == 1, ident
    return pat.sub(lambda m: m.group(1) + text + m.group(3), html)
html = put(put(html, "presets", p_text), "screens", s_text)
open(PAGE, "w", encoding="utf-8", newline="\n").write(html)
print(len(html), "chars,", html.count("\n") + 1, "lines")
