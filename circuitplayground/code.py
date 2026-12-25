# Plant / mushroom MIDI -- Circuit Playground Express (CircuitPython 10)
#
# Needs mushroom.mpy on the CIRCUITPY drive next to this file.
#
# Wiring for SENSOR="555" (a TLC555, not an NE555, on a breadboard):
#   board 3.3V -> 555 pin 8 (VCC) and pin 4 (RESET);  board GND -> pin 1
#   3.3V --[ 10k ]-- pin 7 (DISCH)
#   pin 7 --clip--> electrode 1   (the leaf)   electrode 2 --clip--> pins 6+2
#   pins 6+2 (joined: THRES, TRIG) --[ 220 pF, marked 221 ]-- GND
#   pin 3 (OUT) --[ 1k ]-- board A1
#
# Wiring for SENSOR="divider" (no 555):
#   3.3V pad --[ R_FIXED ]-- A1 pad --clip--> electrode 1
#   GND pad  -------------------------clip--> electrode 2
#
# Presets -- button A = next, button B = previous. After a press, the number of
# lit pixels shows the preset; the board remembers it after power-off.
#   1 Original    green    your ROOT / SCALE below
#   2 Diatonic    violet   C D E F G A B C  (crystal bowls)
#   3 Pentatonic  amber    C D E G A        (Tibetan bowls)
#   4 Endocrine   blue     C# D# F# G# A#   (crystal bowls)
#   5 Chromatic   pink     all 12 notes     (Tibetan bowls)
#   6 Triad       teal     C E G            (crystal bowls + binaural drone)
#
# Edit the settings below and save; the board restarts with them.
# The serial console prints the resistance between the electrodes every 2 s (and,
# with the 555, its frequency). Set R_REF ("555") or R_FIXED ("divider") near
# that number for the best sensitivity.

import gc
import board
gc.collect()
import mushroom

mushroom.run(
    SENSOR="555",             # "555" = TLC555 timer; "divider" = the old 1M resistor wiring
    SENSOR_PIN=board.A1,      # pad that gets the 555's output (or the divider's middle)
    TIMER_R1=10000,           # 555: ohms between 3.3V and pin 7
    TIMER_C_NF=0.22,          # 555: capacitor from pins 6+2 to GND, in nF (220 pF, marked 221).
                              #   Keeps the output well above 60 Hz: with 1 nF it ran near
                              #   60 Hz and locked to mains hum.
    R_REF=12000000,           # 555: a leaf of this many ohms reads 0.5. Set it near the resting
                              #   leaf resistance, so the reading sits near the middle.
    R_FIXED=1000000,          # divider only: ohms between 3.3V and A1
    SENSITIVITY=2.5,          # lower = more notes (try 1.8 to 4.0)
    PRESET=1,                 # preset to start in (changing this overrides the buttons' saved choice)
    ROOT=60,                  # Original preset: lowest melody note (60 = middle C)
    SCALE=(0, 2, 4, 7, 9),    # Original preset: major pentatonic. Minor: (0, 3, 5, 7, 10)
    OCTAVES=2,                # Original preset
    MELODY_CH=0,              # 0 = MIDI channel 1
    DRONE_CH=1,               # 1 = MIDI channel 2; None = no drone
    PLOT=False,               # True: graph changes vs. thresholds in Mu's plotter
)
