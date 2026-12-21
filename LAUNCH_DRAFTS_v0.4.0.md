# Launch drafts: OpenStitch Studio v0.4.0

Drafts only, nothing has been posted. You post these yourself: Reddit is blocked in Claude's Chrome tool, and it is better coming from you anyway.

**Before you post**
1. Stitch at least one test file and take a photo. A photo of fabric convinces far more than any screenshot.
2. Replace the two `[...]` placeholders in draft 1 with what really happened. If you have not stitched anything yet, keep the "not tested on a real machine" sentence.
3. Read each subreddit's self-promotion rules first, and message the mods if unsure.

---

## 1. Reddit: r/MachineEmbroidery

**Title:**
> I built a free, open-source digitizing program that checks your design before you stitch it. Looking for testers with real machines.

**Body:**
```markdown
Hi all! I've been working on **OpenStitch Studio**, a free, open-source embroidery digitizing program for Windows, Mac and Linux. It's not trying to be Wilcom, but it's getting useful, and I'd love feedback from people who actually stitch.

**What it does**
- Turns a logo or drawing into stitches automatically, or lets you digitize by hand with fills, satin columns and running stitch.
- **Checks your design before you waste thread:** you get a score out of 100 and plain explanations such as "too dense here" or "this stitch is too long", with buttons that jump to the spot and fix it.
- **Shows how the fabric will pull in** on the fabric you choose (T-shirt, denim, towel, cap and more), and suggests a stabilizer and needle.
- **Small lettering font** made for sizes from about 3 mm.
- Saves directly to a USB stick in the right format: DST, PES, JEF, EXP, VP3, U01 or XXX.
- Works in 9 languages.

**The honest part:** [I stitched this on a ___ and here's how it came out / it has not been tested on a real machine yet]. The fabric pull is an estimate until you calibrate it: you stitch one small test bar, measure it, and the program uses your real value. [Add what surprised you in your own test.]

**What would really help:** if you stitch a test file on your machine (Brother, Janome, Tajima, Melco, Bernina, Pfaff...), a photo and one sentence on what went right or wrong would mean a lot. Bug reports and wishes are welcome too.

Free download (no account): https://openstitch.treemont-studio.com/
```

Attach: your stitch-out photo first. `assets/screenshot_check.png` makes a good second image.

---

## 2. Reddit: r/opensource or r/Python

Post this a day after draft 1.

**Title:**
> OpenStitch Studio: open-source embroidery digitizing in Python, with a physics check that found bugs my normal tests missed

**Body:**
```markdown
Commercial embroidery digitizing software can cost well over a thousand dollars and is often Windows-only. OpenStitch Studio is an AGPL alternative in Python: PySide6 for the UI, Shapely, OpenCV and scikit-image for geometry and auto-digitizing, and pyembroidery for machine formats. It runs on Windows, Mac and Linux.

I don't have every embroidery machine, so the interesting problem was testing without one:

- **Fabric simulation:** a spring lattice solved with SciPy models how thread tension pulls the fabric, so it can predict gaps between objects.
- **Export round trip:** 34 test designs in 9 machine formats, re-read by an independent parser and compared stitch by stitch.
- **Fuzzing with Hypothesis,** damaged files, and a monkey test clicking through the real Qt window.
- **"Does every setting do anything?" tests.**

What they found:

- Satin density silently did almost nothing above 0.4 mm. Every stitch was valid, so no normal test noticed.
- One "ü" in a thread name corrupted VP3 files, because the length was written in characters instead of bytes.
- A path along a shape's edge skipped the ring's start corner, which sewed a stray stitch across holes.

Repo: https://github.com/lb2002/openstitch. Help is very welcome, especially from anyone with an embroidery machine or native speakers who can check the machine-translated languages (Italian, Portuguese, Dutch, Polish, Turkish).
```

---

## 3. Forums and Facebook groups (short)

```text
Free and open-source embroidery digitizing program for Windows, Mac and Linux: OpenStitch Studio v0.4.0.
It turns images into stitches, checks your design before you stitch, shows how your fabric will pull in, and exports DST, PES, JEF, EXP, VP3 and U01.
I'm looking for people to try a test stitch-out on their machines and tell me how it went:
https://openstitch.treemont-studio.com/
```

---

## 4. German version for Swiss and German groups (short)

```text
Kostenloses Open-Source-Stickprogramm für Windows, Mac und Linux: OpenStitch Studio v0.4.0.
Es macht aus Bildern Stiche, prüft dein Design vor dem Sticken, zeigt, wie sich dein Stoff zusammenzieht, und speichert als DST, PES, JEF, EXP, VP3 und U01.
Ich suche Leute, die eine Probe auf ihrer Maschine sticken und mir erzählen, wie es gelaufen ist:
https://openstitch.treemont-studio.com/
```

---

## Suggested order
1. Stitch one test file and take a photo.
2. Post draft 1 on r/MachineEmbroidery as a photo post, and answer comments for the first few hours.
3. A day later, post draft 2 on r/opensource or r/Python.
4. After that, use drafts 3 and 4 in forums and groups where promotion is allowed.

## Expect these questions
- **"Does it work on my machine?"** Say honestly that real-machine testing is what you are asking for.
- **"Why does my Mac block it?"** The app is not signed by Apple. The steps are in the release notes.
- **"Is it really free?"** Yes. It is AGPL-3.0 and needs no account.
