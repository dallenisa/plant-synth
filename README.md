# Plant Singing Bowl

A DIY biodata-sonification instrument in the spirit of PlantWave: two electrodes on a leaf, a
Circuit Playground Express that measures how easily electricity flows through the plant, and a
Raspberry Pi that turns those changes into sound.

The default sound is a **gently resonating singing bowl**: a warm, continuously "rubbed" bowl whose
brightness, overtones and loudness follow the plant, with a soft mallet strike when someone touches
a leaf. A second, **classic engine** plays the plant as MIDI notes through a General MIDI synth.

```
leaf ──clips──► Circuit Playground Express ──USB-MIDI──► Raspberry Pi 3 ──3.5 mm──► speaker
                (measures the plant, buttons,             (bowl_resonator.py  or
                 lights, MIDI out)                          mushroom_synth.py)
```

> **What you are hearing.** The board measures the electrical resistance between two electrodes on
> the leaf. Much of that signal comes from the contacts themselves: moisture, temperature, mains hum,
> and electrode chemistry. Touching the plant changes it a lot. How that becomes sound is an artistic
> choice, not the plant "speaking" (PlantWave says the same about its own device).

---

## Contents

| Path | Goes on | What it is |
|---|---|---|
| `circuitplayground/code.py` | CIRCUITPY drive | Settings for the board (sensor mode, starting preset, resistor values, scale for the classic engine) |
| `circuitplayground/mushroom.mpy` | CIRCUITPY drive | The board's engine, precompiled for **CircuitPython 10.x** |
| `circuitplayground/mushroom.py` | (source only) | Source of `mushroom.mpy`. **Don't copy it to the board** (see FAQ) |
| `circuitplayground/tests/` | (PC only) | Tests for the board's sensor code, run with fake hardware |
| `pi/bowl_resonator.py` | Pi home folder | Singing-bowl engine (modal synthesis, numpy, plays through `aplay`) |
| `pi/bowl_settings.txt` | Pi home folder | Settings for the bowl engine |
| `pi/presets.json`, `pi/presets.py` | Pi home folder | What each of the board's 6 presets sounds like (sounds, scales, controller routing, drums), and the code both engines and the web page use to read it (see [Presets](#presets-what-each-button-sounds-like)) |
| `pi/mushroom_synth.py` | Pi home folder | Classic engine: MIDI notes through FluidSynth |
| `pi/make_bowls.py` | anywhere | Builds `bowls.sf2`, the singing-bowl sounds used by the classic engine |
| `pi/control_server.py`, `pi/web/` | Pi home folder | Web control page for the bowl settings (see [Web control page](#web-control-page)) |
| `pi/systemd/*.service` | `/etc/systemd/system/` | Start either engine, and the control page, automatically at boot |
| `pi/journald/90-plantsynth-volatile.conf` | `/etc/systemd/journald.conf.d/` | Keeps logs in RAM (32 MB, erased on reboot) |
| `pi/sudoers.d/plantui` | `/etc/sudoers.d/` | Lets the control page start, stop, restart, enable and disable the two engines, and nothing else |

---

## Hardware

- Adafruit **Circuit Playground Express** (CircuitPython 10.x)
- **Raspberry Pi 3 Model B** with Raspberry Pi OS (64-bit), and powered speakers or headphones on its 3.5 mm jack
- For the 555 sensor: a breadboard, a **TLC555** timer (the CMOS part, **not an NE555**), **10 kΩ** and **1 kΩ**
  resistors and a **220 pF** capacitor (marked **221**). Or, for the divider instead: a **1 MΩ resistor** (or ten 100 kΩ in series)
- A few jumper wires, two **alligator clips**
- Electrodes: small squares of **aluminium foil** folded over the leaf, plus a little **damp paper
  towel** under each for a good contact. For mushrooms, push jumper-wire pins into the stem instead.

### Wiring

There are two ways to measure the leaf. Choose with `SENSOR` in `code.py`.

#### 555 timer (`SENSOR="555"`, the default)

A TLC555 astable on a breadboard, powered from the board's 3.3V. The leaf is its R2, so the leaf's resistance
sets the output frequency, and the board times the pulses.

```
board 3.3V ──► pin 8 (VCC), pin 4 (RESET)          board GND ──► pin 1 (GND)

3.3V ──[ 10 kΩ ]── pin 7 (DISCH)
                   pin 7 ── clip ──► electrode 1 ~~ leaf ~~ electrode 2 ── clip ──► pins 6 + 2
                                                                   pins 6 + 2 (joined) ──[ 220 pF ]── GND
pin 3 (OUT) ──[ 1 kΩ ]── board A1
```

Use a **TLC555** (or another CMOS 555). An NE555 needs at least 4.5 V, and its bias currents are far too large
for a leaf of several megohms.

With R1 = 10 kΩ, R2 = the leaf and C = 220 pF (marked 221): `f = 1.44 / ((R1 + 2*R2) * C)`, so a 12 MΩ leaf
gives a square-ish wave of about 270 Hz. The board turns the period back into R2 and then into the same 0-1 reading
the divider gives, `R2 / (R2 + R_REF)`, so the Pi needs no changes. Set `TIMER_R1` and `TIMER_C_NF` to the parts
you used, and `R_REF` near your leaf's resting resistance, which centres the reading near 0.5 (the default is
12 MΩ). No pulses for 0.2 s means open circuit; a very fast output means the electrodes are touching.

Keep the output well above 60 Hz. In testing, a 1 nF capacitor put it near 60 Hz, where the 555 locked to mains
hum; 220 pF works. **If the `555:` line sits at exactly 60.0 Hz**, re-wet the electrodes and twist the two leaf
leads together.

The status line is followed by the measurement, for example `555: 273.2 Hz | leaf ~12000 kOhm`. At start-up the
board prints whether it times pulses with `pulseio` (normal) or, if that isn't available, counts them with
`countio`, which updates only twice a second and is much coarser.

#### Voltage divider (`SENSOR="divider"`)

The original wiring still works: set `SENSOR="divider"` in `code.py`.

```
3.3V pad ──[ 1 MΩ ]── A1 pad ── clip ──► electrode 1 (foil on the leaf)
GND pad  ────────────────────── clip ──► electrode 2 (foil on another part of the leaf/plant)
```

The plant is the lower half of a voltage divider. Set `R_FIXED` in `code.py` to the resistor's value.

In both modes the board prints the plant's resistance every 2 s; a reading between about 0.3 and 0.8 works best.

---

## Setup

### 1. Circuit Playground Express

1. Install **CircuitPython 10.x** (double-press reset, drag the `.uf2` from circuitpython.org onto `CPLAYBOOT`).
2. Copy `code.py` and `mushroom.mpy` from `circuitplayground/` onto the **CIRCUITPY** drive.
   If `neopixel` is reported missing, copy `neopixel.mpy` from the Adafruit library bundle into `CIRCUITPY/lib`.
3. In the **Mu** editor choose **CircuitPython** mode, open **Serial**, press **Ctrl+D**. You should see
   `Mushroom MIDI running ... free RAM ...` and a status line every 2 s.

### 2. Raspberry Pi

Flash **Raspberry Pi OS (64-bit)** with Raspberry Pi Imager: device *Raspberry Pi 3*, set a hostname
(e.g. `plantsynth`), user, Wi-Fi and **enable SSH**. Then, over SSH (`ssh <user>@<hostname>.local`):

```bash
sudo apt update
sudo apt install -y fluidsynth fluid-soundfont-gm python3-mido python3-rtmidi
python3 -m venv --system-site-packages ~/mushroom
~/mushroom/bin/pip install pyfluidsynth
amixer -c Headphones sset PCM 100% && sudo alsactl store      # full headphone-jack level
```

Get the files from `pi/` into your home folder on the Pi, either by cloning on the Pi:

```bash
git clone https://github.com/dallenisa/plant-synth.git ~/plant-synth
cp ~/plant-synth/pi/*.py ~/plant-synth/pi/bowl_settings.txt ~/plant-synth/pi/presets.json ~/plant-synth/pi/systemd/*.service ~/
```

or by copying from **PowerShell on a Windows PC**, run inside the repo's `pi` folder (not inside the SSH session):

```powershell
scp bowl_resonator.py bowl_settings.txt presets.py presets.json mushroom_synth.py make_bowls.py systemd/plantbowl.service systemd/plantsynth.service <user>@<hostname>.local:~/
```

Optional, for the classic engine's bowl presets: `~/mushroom/bin/python make_bowls.py bowls.sf2`
(a few seconds on a desktop, longer on a Pi 3).

Plug the Circuit Playground into a Pi USB port and try it:

```bash
~/mushroom/bin/python bowl_resonator.py --device plughw:CARD=Headphones
```

### 3. Start at boot

Edit the username in the service file if yours isn't `plantsynth`, then:

```bash
sudo cp plantbowl.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now plantbowl
journalctl -u plantbowl -f          # watch it (Ctrl+C stops watching, not the sound)
```

**Switching engines** (only one can use the sound card):

```bash
sudo systemctl disable --now plantbowl && sudo systemctl enable --now plantsynth   # classic
sudo systemctl disable --now plantsynth && sudo systemctl enable --now plantbowl   # bowl
```

Shut down with `sudo shutdown now` and wait for the green light to stop before unplugging.

---

## Using it

### Buttons and lights

**Button A** = next preset, **B** = previous. After a press, the number of lit pixels shows the preset,
and the board remembers it after power-off. A slow dot follows the signal, pixels flash on events,
and **all pixels dim red** means no usable signal (check the clips or contacts).

| # | Colour | Bowl engine | Classic engine |
|---|---|---|---|
| 1 | green | Tibetan metal bowl on the `root` setting, with a fifth and an octave | your scale from `code.py`, vibraphone and warm pad |
| 2 | violet | Diatonic: crystal bowls on C (C, G, C) | C major, crystal bowls |
| 3 | amber | Pentatonic: Tibetan bowls on C (C, G, A) | C pentatonic, Tibetan bowls |
| 4 | blue | Endocrine: crystal bowls on C♯ (C♯, G♯, D♯) | C♯ D♯ F♯ G♯ A♯, crystal bowls |
| 5 | pink | Chromatic: Tibetan bowls in open fourths (C, F, B♭) | all 12 notes, Tibetan bowls |
| 6 | teal | Triad: crystal C-E-G, binaural hum (5 Hz between the ears; use headphones) | C-E-G, crystal bowls and binaural drone |

### How the plant controls the bowl

| The plant… | The bowl… |
|---|---|
| is calm | hums softly (`hum`) and drifts a few cents in pitch and tone with the slow baseline |
| is touched (a clear touch dips the reading 10-15% or more) | answers with a soft mallet strike about 0.3 s later |
| is being handled | brightens, a second bowl blooms in, and the sound swells over a few seconds |
| changes moderately | occasional softer strikes and rare muted wooden touches |
| loses contact | the rubbing stops and the bowl simply rings out |

All thresholds are relative to the plant's own everyday noise, which the engine learns only from
calm moments, so a damp leaf reading 0.3 and a waxy orchid reading 0.95 both work, and handling the
plant doesn't make it less sensitive.

### The status line (every 10 s)

```
electrode 0.5480 (range 0.5316-0.5705, typical change 0.00251) | preset 5 | rub 0.63 | brightness 0.27 | pitch -4.0 c | strikes 1, wood 0 | cpu 22%
```

`electrode` = smoothed reading (range over the last 10 s); `typical change` = the plant's everyday
noise; `rub` = how hard the bowl is being "rubbed" (0-1); `cpu` = share of one Pi core (keep it under ~80%).

### Bowl settings (`bowl_settings.txt`)

| Setting | Default | What it does |
|---|---|---|
| `sensitivity` | 1.0 | How strongly touches swell the bowl and how small a touch can strike (1–3). Safe to raise: it never drops below the plant's own noise (see FAQ) |
| `smoothing` | 2.0 | Seconds of smoothing on slow tone changes |
| `hum` | 0.1 | Resting hum level: 0 = silent until touched, 0.3 = steady drone |
| `brightness` | 0.40 | 0 dark/warm … 1 bright/shimmery |
| `resonance` | 20 | Seconds the main bowl rings |
| `root` | 50 | Pitch of preset 1 and octave of the others (MIDI note: 50 = D3, 57 = A3, 60 = C4) |
| `pitch_drift` | 6 | Cents of gentle pitch movement (0 = fixed) |
| `strike_density` | 0.35 | 0 = no strikes … 1 = most frequent |
| `wood` | 0.4 | Level of rare wooden touches (0 = none) |
| `reverb` | 0.25 | 0 dry … 0.6 spacious |
| `volume` | 0 | dB; a limiter prevents clipping |

The engine re-reads this file about once a second while it runs, so edits apply without a restart: `volume`,
`reverb`, `brightness`, `hum`, `sensitivity`, `strike_density`, `pitch_drift`, `wood` and `smoothing` at once;
`root` and `resonance` rebuild the bowls with the usual crossfade. (An older engine needs
`sudo systemctl restart plantbowl`.) Or use the [web control page](#web-control-page). Any setting can also be
given on the command line (`--hum 0.2`), which overrides the file.

**Darker:** `brightness 0.2`, `pitch_drift 3`. **Softer:** `volume -6`, `hum 0.05`.
**Less percussive:** `strike_density 0.1`, `wood 0`. **More spacious:** `resonance 30`, `reverb 0.4`.

---

## Web control page

Adjust the bowl from a phone or laptop on the same Wi-Fi instead of editing `bowl_settings.txt` over SSH.
Open `http://<pi address>:9999`, move the sliders, press **Save & apply**, and the bowl changes within a
second or two, without restarting. There's a **Restart engine** button for when something seems stuck.

![The control page on a phone](docs/web-control-phone.png)

The page shows the live reading, preset, rub, brightness, CPU and last event at the top, and has buttons
to switch between the bowl and classic engines (the one you pick is also the one that starts at boot).
**Undo** brings back the file as it was before the last
save (press it again to redo), **Reset** puts every setting back to its default. Your comments in
`bowl_settings.txt` are kept.

> **Anyone on your Wi-Fi can use this page; there is no password.** Don't forward port 9999 on your router.

The **Presets** tab edits what the board's six buttons sound like: see [Presets](#presets-what-each-button-sounds-like).

### Install

On the Pi, from the folder where you cloned the repo (`~/plant-synth`), with `plantsynth` replaced by your
username if it differs (edit `plantui.service` and `plantui` first):

```bash
sudo apt install -y python3-flask
cp pi/control_server.py pi/presets.py ~/ && cp -r pi/web ~/
cp -n pi/presets.json ~/                          # -n: never overwrite presets you've already edited
# the engines must be the versions that reload live and write status.json:
cp pi/bowl_resonator.py pi/mushroom_synth.py ~/ && sudo systemctl restart plantbowl
# if the classic engine is the one you use, restart that one instead (never both: they share the sound card):
#   sudo systemctl restart plantsynth
sudo cp pi/systemd/plantui.service /etc/systemd/system/
sudo install -m 0440 -o root -g root pi/sudoers.d/plantui /etc/sudoers.d/plantui   # re-run this when updating: it now also allows enable/disable --now
sudo visudo -c                                   # must say "parsed OK"
sudo systemctl daemon-reload
sudo systemctl enable --now plantui
sudo systemctl restart plantui                   # when updating an existing install
```

If you only update `control_server.py` and not the sudoers file, switching engines fails with a "sudo: a password
is required" error and changes nothing (the engine that was running keeps running).

The server runs under the system Python (`python3-flask` is the only new dependency) and keeps
`bowl_settings.txt` and `status.json` next to itself in your home folder. The sudoers file lets that user run
only `systemctl restart|start|stop` and `enable|disable --now` on `plantbowl` and `plantsynth`, without a password.
To try the page on a PC without a Pi: `python control_server.py --dry-run --port 9999`.

### Presets: what each button sounds like

The board's six presets (buttons A and B) are defined in **`presets.json`**, next to the scripts. The **Presets**
tab edits it: six cards (number, colour, name); tap one to change

- **Bowl engine:** material (one of five, below), the main pitch as a note name or *follow the root setting*,
  up to three companion bowls as intervals above it (fifth, octave, ninth, ...), and the binaural hum;
  The materials (bowl engine only; all are tuned to about the same loudness, so changing one doesn't jump the volume):
  - **Metal**: Tibetan bowl, warm and slightly inharmonic, with a noticeable shimmer (the original sound).
  - **Crystal**: quartz bowl, an almost pure tone with a long ring and a slow gentle pulse.
  - **Glass**: a wine glass: near-harmonic and bright, with a long, clear ring and very little wobble.
  - **Bronze**: a temple bell: strongly inharmonic partials, a long ring and slow, deep beating.
  - **Wood**: a hollow wooden bowl: few modes and a short warm ring; it sounds mostly when struck, with little rubbed tone.

  Each one uses at most four modes per bowl, so the Pi 3's load is the same as before. Existing `presets.json` files
  need no change. The classic engine and `make_bowls.py` (the sampled `bowls.sf2`) are unchanged: materials are for
  the bowl engine's own sound only.

  ![The five material buttons in the preset editor on a phone](docs/web-materials-phone.png)
- **Classic engine:** the melody and the drone instrument, picked from a searchable list of the 128 General MIDI
  sounds in their families, the GM drum kit, and the programs found in `bowls.sf2` (if it's next to the
  scripts). The drone can be switched off.

**Save** writes the file and the running engine notices within a second or two and re-creates the sound (the bowl
engine crossfades as it does for a button press); no restart. **Preview** plays the preset for 20 seconds (one
strike on the bowl engine, a short phrase on the classic one) and then returns to the board's own preset; the
board re-sends its preset every 5 s, and that is ignored during a preview (pressing a button on the board ends the
preview). Preview plays what is *saved*, so it saves your unsaved edits first. **Undo** brings back the file as
it was before the last save (again = redo), **Reset** puts the open preset back to its default (then press Save),
**Reset all** on the list restores all six. The board's firmware doesn't change: it still only sends
"preset N".

![The Presets tab editing preset 6 on a phone](docs/web-presets-editor-phone.png)

The defaults are the sounds the engines had built in, so nothing changes until you edit. Preset 1's classic
sound is the vibraphone and warm pad (`--melody` / `--drone` on `mushroom_synth.py` only apply if `presets.json`
is missing). Everything else (`root`, `resonance`, volume...) stays in `bowl_settings.txt` / the Controls tab.

`presets.json` can also be edited by hand (`"pitch_class"`: `null` or 0-11 with 0 = C; `"companions"`: up to three
semitone numbers 0-24; instruments: `"font"` `"gm"` or `"bowls"`, `"bank"`, `"program"`; the drum kit is
bank 128, program 0). The page and both engines check it the same way, and say what is wrong. The file starts with
`"version": 2`; version 1 files (from before the routing options below) still load, with the old sound exactly.

### Classic engine: scales, controller routing and drums

For the classic engine only (the bowl engine ignores these), each preset has a **Notes**, **Controllers** and
**Drums** part in the editor's Classic section. They are saved in `classic.routing` and, like everything on the
Presets tab, take effect within a second or two. With the defaults the board's notes play exactly as they always
did. The board's firmware is unchanged: it still sends notes on channels 1 and 2, CC1 (how far the plant is from its
baseline) on channel 1 and CC11 (its direction of change) on channel 2.

![The routing controls on a phone](docs/web-routing-phone-s1.png)

**Scale.** *Off* plays the notes the board sends. Choose a scale (major, natural minor, major or minor pentatonic,
dorian, mixolydian, whole tone, blues, chromatic) and a **root**, and every note from the board is moved to the
nearest note of that scale (a note exactly halfway goes down), in any octave. The little keyboard shows the notes;
tap a key to add or remove it, which makes it *Custom*. The scale applies to the melody; the drone plays what the
board sends. Example: root **A** with **Minor pentatonic** gives A C D E G, so a C♯ from the board becomes C.

**Transpose** (−24 to +24 semitones) shifts the melody after the scale is applied. **Keep the melody within a range**
sets a lowest and highest note; a note outside it moves up or down by whole octaves until it fits (so it keeps its
letter), and if the range is shorter than an octave and has no such note it goes to the nearest limit.
Example: a range of C3 to C6 stops a very high or low scale from the board turning shrill or muddy.

**Velocity** reshapes how hard melody notes play: the quietest and loudest result, and a curve. *Linear* spreads the
board's 1-127 evenly between them; *Soft* makes quiet playing louder (it needs less movement for a loud note);
*Hard* does the opposite. The default for bowl sounds is 60-127 so soft notes stay audible (this is the old fixed
rule, now just a setting); other sounds default to 0-127, which changes nothing.

**Controllers.** Two rows, one per CC the board sends, each can be sent to *Off, Vibrato (CC1), Volume (CC7),
Expression (CC11), Filter/brightness (CC74), Reverb send (CC91), Chorus send (CC93), Pan (CC10)* or *Pitch bend*
(± 1-12 semitones). **Lowest / Highest value** squeeze the 0-127 range (for example 40-100 keeps the filter
from closing completely) and **Invert** flips it (a quiet plant gives the high value). Defaults: CC1 to vibrato
(off for bowl sounds, which wobble) and CC11 to expression, as before. Whether a target is audible depends on the
SoundFont: FluidSynth passes every one of these on, but a SoundFont only reacts to a controller it has a modulator
for (volume, expression, pan, reverb, chorus and pitch bend are standard; the filter/brightness CC74 is not in the
basic SoundFont set, so try another target first if you hear nothing).

**Drums.** Turn on *Play the melody as drums* and the melody notes play on MIDI channel 10 with a GM drum kit
(Standard, Room, Power, Electronic, TR-808, Jazz, Brush, Orchestra, SFX) instead of the melody instrument. Each note
of the scale plays one drum from your list, by name: the root plays the first, the next scale note the second and so
on, wrapping round if the scale has more notes than the list. The default list is kick, snare, closed hat, low tom,
mid tom, ride, crash, which suits a 7-note scale like major. With no scale the note letter picks the drum (C the
first, C♯ the second...). Velocity still applies; transpose and range don't. The drone can stay on as a pad.

**A darker sound when the plant is calm.** Scale: A, Minor pentatonic. Drums: off. Controllers: CC1 → *Filter /
brightness*, lowest 20, highest 127, not inverted: CC1 is near 0 when the plant is still, so the filter stays
closed and the sound is dark, and it opens as the plant is touched. (Use *Invert* for the opposite.)
**A drum circle:** Scale: Minor pentatonic, Drums: on with the TR-808 kit and five drums (kick, snare, closed
hat, low tom, ride), Velocity 50-127 *Soft*.

**Held notes.** Each note the board starts is remembered together with the note it produced, so its release always
ends that same note, even if you changed the preset, the scale or the drums in between. When you press a button, or
save a change to the scale, transpose, range or drums of the playing preset, the held melody notes are released
cleanly (no stuck notes); velocity and controller edits don't interrupt anything. The drone is only released when its
instrument changes.

**Preview** plays a short phrase through the routing (a rising phrase on the melody, or a run through the scale's
drums, plus a drone note), so what you hear is what the board will produce.

**MIDI activity.** With the classic engine running, the **Controls** tab shows the last 20 notes the board played
(the note it sent, and `→` the note or drum it became), and the latest CC1 and CC11 values with what they were sent
to, so you can tune by watching. It comes from `status.json`, which the classic engine now writes too
(`--status` changes where).

**If `presets.json` is invalid** (a typo from hand-editing, or a damaged copy): at start-up the engines log
`presets: presets.json is invalid: ... -- using the built-in presets` (see the Logs tab, or
`journalctl -u plantbowl -b`) and play the defaults; the Presets tab shows the same reason in red. If it breaks
while an engine is running, the engine keeps playing what it already had and logs `keeping the presets already
playing`. Fix the file, or just press **Save** on the Presets tab, which writes a valid one; **Reset all** (or
deleting the file) goes back to the defaults. The previous version is kept as `presets.prev.json`.
If **Preview** says the engine didn't answer, the engine isn't running or is an older version (copy the new
`bowl_resonator.py` / `mushroom_synth.py` and `presets.py` and restart it once). Preview talks to the engine over
UDP port 9977 on `127.0.0.1` only (`--control-port` changes it).

**Tests** (no Pi needed): `cd pi && python -m unittest discover -s tests -v` (needs `numpy` and `flask`).
Board sensor code (plain Python, nothing to install): `cd circuitplayground && python -m unittest discover -s tests -v`.
`python bowl_resonator.py --simulate --no-audio` runs the bowl engine in real time without a sound card, handy
for watching a preset edit being picked up.

### Logs view

The **Logs** tab shows this boot's journal for the bowl engine, the classic engine and the web page itself
(only those three units), refreshing every 2 s; **Pause** freezes it, **Copy** copies it, and lines containing
"error" or "failed" are red. To keep logs in RAM (nothing written to the SD card, erased on every reboot):

```bash
sudo install -D -m 0644 pi/journald/90-plantsynth-volatile.conf /etc/systemd/journald.conf.d/90-plantsynth-volatile.conf &&
sudo systemctl restart systemd-journald
```

The service user must be allowed to read the journal. Check with `groups`; if `systemd-journal` (or `adm`)
isn't listed, run `sudo usermod -aG systemd-journal psadmin` (use your username, the one in `plantui.service`),
then `sudo systemctl restart plantui`.

### Finding the address

- `http://plantsynth.local:9999` (use your Pi's hostname) works on most phones and laptops; some Android
  versions can't resolve `.local` names.
- Otherwise run `hostname -I` on the Pi, or look it up in your router's list of connected devices, and use
  `http://192.168.x.y:9999`.

### Give the Pi a fixed address

If the address changes after a reboot, tell your router to always hand the Pi the same one (a *DHCP
reservation*, sometimes called "static lease" or "address reservation"):

1. Find the Pi's MAC address: `ip link show wlan0` (the `link/ether` value), or read it in the router's device list.
2. Log in to the router (usually `192.168.0.1` or `192.168.1.1`; the address is printed on the router).
3. Open its LAN / DHCP settings and add a reservation: choose the Pi (or type its MAC address) and pick an
   address outside the router's normal DHCP pool, e.g. `192.168.1.50`.
4. Save, then reboot the Pi (`sudo reboot`). It will come back at that address; bookmark `http://192.168.1.50:9999`.

Leave the Pi itself on automatic (DHCP): the reservation is made in the router, so nothing on the Pi changes.

### Notes

- Switching engines from the page starts one and stops the other for now; it doesn't change which one
  starts at boot (use the `enable`/`disable` commands above for that).
- The classic engine has no bowl settings, so there Save only writes the file and doesn't restart anything.
- Logs: `journalctl -u plantui -f`.
  The page polls the server every second or two, so the server does not log each request (only warnings and errors, plus its own start-up lines); otherwise it would fill the journal.

---

## How it works

**Board (`mushroom.py`).** Takes a reading 100 times a second (in 555 mode from the pulses on A1 timed since the
last one; in divider mode from A1's voltage with 16x oversampling), filters it, and sends over USB-MIDI:

| MIDI | Meaning | Used by |
|---|---|---|
| ch 1 notes, CC1 | melody notes on sudden changes; distance from baseline | classic |
| ch 2 notes, CC11 | drone that moves with the slow baseline; its swell | classic |
| ch 15 pitch bend | the smoothed reading itself, 14-bit, 25x per second | bowl |
| ch 16 program change | current preset (re-sent every 5 s) | both |

Out-of-range readings shorter than about 1 s are ignored rather than treated as a lost contact.
The engine is precompiled to `.mpy` because the board's 32 KB of RAM is too small to compile it.

**Bowl engine (`bowl_resonator.py`).** A modal synthesizer: each bowl is a set of resonators at
slightly inharmonic mode ratios (Tibetan ×1, 2.76, 5.18, 8.3; crystal ×1, 2.71, 5.1), each mode a
close pair of frequencies so it beats slowly. A coherent "rubbing" drive at each resonance follows
the plant, and strikes are 35-41 ms felt-mallet envelopes. Each audio block is solved exactly in
closed form with numpy (no per-sample Python loops), mixed through a soft partitioned-convolution
reverb and a limiter, and played via `aplay` at 24 kHz (everything audible here is below 5 kHz).
Preset changes crossfade over a few seconds. About 20-35% of one Pi 3 core.

**Testing without a plant:** `--simulate` uses a clearly labelled synthetic signal; `--render out.wav
--seconds 120` writes audio offline; `--log file.csv` records the reading and every event, and
`--input-csv file.csv` replays it.

**Classic engine (`mushroom_synth.py`).** Plays the board's notes through FluidSynth with the General
MIDI soundfont, switching to `bowls.sf2` (sampled crystal and Tibetan bowls) for presets 2-6.

---

## FAQ / troubleshooting

**No sound, and the log says `Failed to open the "default" audio device`.**
Over SSH there is no desktop audio session. Send audio straight to the jack with
`--device plughw:CARD=Headphones` (`aplay -l` lists the cards).

**It's very quiet.**
Run `amixer -c Headphones sset PCM 100% && sudo alsactl store` (the level can reset on reboot), raise
`volume` (+6 to +10), and make sure the speaker is powered. Small speakers barely reproduce low notes,
so try `root = 57` (A3) or 60 (C4).

**The board shows `MemoryError` and nothing runs.**
The Circuit Playground can't compile the engine itself. Use `mushroom.mpy`, and make sure
`mushroom.py` is **not** on CIRCUITPY (the board prefers the `.py` if both are present).
`mushroom.mpy` is built for CircuitPython 10.x; for another major version, rebuild it with the matching
`mpy-cross mushroom.py`.

**The board's reading is above 0.9, or says `NO CONTACT`.**
The contact is too dry. Put damp paper towel under the foil and clip onto the flat part of the leaf.
If the plant's resistance is still far above the resistor, raise `R_REF` (555), or add resistance in series and
update `R_FIXED` (divider).

**All the pixels go red and the sound drops out when I touch the plant.**
The reading briefly jumps out of range: the leaf or clip moves, or your hand adds mains hum. Blips under
about 1 s are ignored. If it keeps happening, re-wet the contacts and tape the wires so the clips don't
pull on the leaf.

**555 mode says `NO CONTACT` with the electrodes on.**
No pulses are reaching A1. Check that pin 4 and pin 8 are both on 3.3V, pin 1 and the capacitor are on the
board's GND, pins 6 and 2 are joined, and pin 3 goes to A1 through the 1 kΩ.

**The bowl engine says `connected, but no electrode data`.**
The board has older firmware. Copy the current `mushroom.mpy` to CIRCUITPY.

**There's a constant bowl sound.**
Lower `hum` (0 = silent until the plant is touched). If it started after raising `sensitivity`,
update `bowl_resonator.py`: older versions let the plant's resting noise through at higher settings.

**Touches aren't sensitive enough.**
Raise `sensitivity` (1 to 3). Touches then swell the bowl more and smaller touches can strike it. The
engine never sets its thresholds below the noise it learns from the plant at rest, so a higher value
doesn't add hum or strikes when nobody is touching. Measured in simulation, with a leaf whose reading
wobbles about ±0.02 at rest and `hum = 0.1`:

| `sensitivity` | bowl level at rest | swell from a touch that dips the reading 5% / 7% / 10% | strikes per 10 touches that dip 7% / 10% / 15% | strikes with nobody touching |
|---|---|---|---|---|
| 1 | 0.12 | 0.30 / 0.44 / 0.61 | 2 / 8 / 10 | about 2 per hour |
| 2 | 0.14 | 0.45 / 0.65 / 0.82 | 2 / 9 / 10 | about 2 per hour |
| 3 | 0.15 | 0.56 / 0.77 / 0.90 | 2 / 9 / 10 | about 2 per hour |

Levels run from 0 (silent) to 1 (full). Touches that move the reading less than the plant's own noise
can't be told apart from it at any setting, so they swell the bowl without striking it. Less noise at
the contacts (damp, still, away from power cables) makes lighter touches register.

**The buttons don't change the sound.**
They change presets in both engines (see the table above). Check the log shows `Preset N: ...` when you
press. If not, the board may be running older firmware.

**Crackles or dropouts.**
Check `cpu` in the status line. Above ~80%, stop other programs, or lower `resonance` / switch off `wood`.

**`ssh: Could not resolve hostname`.**
Use `user@hostname.local` (with `@`, not a dot) or the Pi's IP address (`hostname -I` on the Pi,
or your router's device list).

**`scp` says `Could not resolve hostname c:`.**
You ran `scp` inside the SSH session on the Pi. Run it in PowerShell on the PC. If your browser saved
a second download as `file (1).py`, quote that name.

**Pasting a multi-line command into the terminal breaks it.**
Paste blocks without leading spaces, or use the ready-made files in `pi/systemd/` with `sudo cp`.

**The Pi keeps dropping off Wi-Fi.**
Turn off Wi-Fi power saving:
`sudo nmcli connection modify "$(nmcli -g NAME connection show --active | head -1)" 802-11-wireless.powersave 2 && sudo reboot`

**Which Mu mode?** CircuitPython. **Which Pi?** A Pi 3 (headphone jack, 4 USB ports); a Pi Zero has no
analog audio and too little CPU for the synth.

---

## Credits

Inspired by [PlantWave](https://plantwave.com) and the open-source
[Biodata Sonification](https://www.tindie.com/products/e4progress/biodata-sonification-midi-interface-arduino-shield/)
project by Electricity for Progress, whose design measures the plant with a 555 timer
(more sensitive than a voltage divider; the `555` sensor mode here works the same way).

---

## License

Released under the [MIT License](LICENSE): free to use, modify and share, as long as the copyright
notice is kept.
