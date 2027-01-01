#!/usr/bin/env python3
"""Compare the visible text of two bloodcg pages.

Used to prove the generated page carries every sentence the hand-written reference page carried: the
reference is the copy that was reviewed for honesty, so a segment missing from the generated page is a
dropped claim, and a segment present only in the generated page is new copy that has to be reviewed.
Numbers are not re-checked here (tools/check_site.py does that); this is a copy diff only.

    tools/text_diff.py docs/index.html site/target/site-dist/index.html
"""

import re
import sys
import html as htmlmod


def segments(path):
    text = open(path, encoding="utf-8").read()
    text = re.sub(r"<head\b.*?</head>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<script\b.*?</script>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<style\b.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = htmlmod.unescape(text).replace("\u00a0", " ")
    out = []
    for chunk in re.split(r"(?<=[.;:!?])\s+|\n+", text):
        chunk = re.sub(r"\s+", " ", chunk).strip()
        if len(chunk) > 3:
            out.append(chunk)
    return out


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    ref, gen = segments(sys.argv[1]), segments(sys.argv[2])
    print(f"reference: {len(ref)} segments   generated: {len(gen)} segments")
    g = "\n".join(gen)
    missing = [s for s in ref if s not in g]
    added = [s for s in gen if s not in "\n".join(ref)]
    print(f"\ncopy in reference, not in generated: {len(missing)}")
    for s in missing:
        print("  -", s[:200])
    print(f"\ncopy only in generated: {len(added)}")
    for s in added:
        print("  +", s[:200])
    common = sum(1 for s in ref if s in g)
    print(f"\nreference segments carried over: {common}/{len(ref)}")
    print("\n(sentence segments differ on reworded copy; the counts below are the real signal.)")

    def words(segs):
        bag = {}
        for s in segs:
            for w in re.findall(r"[A-Za-z][a-z]{4,}", s):
                bag[w.lower()] = bag.get(w.lower(), 0) + 1
        return bag

    rw, gw = words(ref), words(gen)
    gone = sorted(w for w in rw if w not in gw)
    new = sorted(w for w in gw if w not in rw)
    print(f"\nwords in reference and not in generated ({len(gone)}): ")
    for i in range(0, len(gone), 12):
        print("   ", " ".join(gone[i:i + 12]))
    print(f"\nwords only in generated ({len(new)}):")
    for i in range(0, len(new), 12):
        print("   ", " ".join(new[i:i + 12]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
