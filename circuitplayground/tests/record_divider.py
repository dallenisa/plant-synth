"""Re-record golden_divider.json from a mushroom.py that predates the 555 mode:

    git show 2dfb6c2:circuitplayground/mushroom.py > old.py
    python record_divider.py old.py
"""
import hashlib
import json
import os
import sys

import fakes

HERE = os.path.dirname(os.path.abspath(__file__))


def record(path, **kw):
    world = fakes.World()
    world.adc = fakes.divider_signal
    fakes.run(fakes.load(world, path), world, 45000, **kw)
    midi = "".join("%d %s\n" % (t, b.hex()) for t, b in world.midi)
    return {"midi_messages": len(world.midi),
            "midi_sha256": hashlib.sha256(midi.encode()).hexdigest(),
            "lines": world.lines}


if __name__ == "__main__":
    with open(os.path.join(HERE, "golden_divider.json"), "w", newline="\n") as f:
        json.dump(record(sys.argv[1]), f, indent=1)
