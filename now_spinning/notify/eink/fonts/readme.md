# Bundled fonts

Fonts for the e-ink now-playing display (`notify/eink/`), bundled so the Pi
needs no font install. All are licensed under the SIL Open Font License 1.1;
each family's full license (with its copyright notice) sits beside it.

| File(s)                                               | Family           | License                   | Source                                                        |
| ----------------------------------------------------- | ---------------- | ------------------------- | ------------------------------------------------------------- |
| `DMSerifDisplay-Regular.ttf`                          | DM Serif Display | `OFL-dmserifdisplay.txt`  | https://github.com/google/fonts/tree/main/ofl/dmserifdisplay  |
| `InstrumentSerif-Regular.ttf`                         | Instrument Serif | `OFL-instrumentserif.txt` | https://github.com/google/fonts/tree/main/ofl/instrumentserif |
| `JetBrainsMono-Regular.ttf`, `JetBrainsMono-Bold.ttf` | JetBrains Mono   | `OFL-jetbrainsmono.txt`   | https://github.com/JetBrains/JetBrainsMono/releases (v2.304)  |

DM Serif Display's copyright names Adobe and the Reserved Font Name "Source":
the family is built on Source Serif's OFL base, and the font's own embedded
copyright contains the same notice. The fonts are bundled unmodified.

JetBrains Mono comes from the upstream release rather than Google Fonts, which
ships it only as a variable font; these are the static Regular and Bold
instances. It replaced Space Mono, whose bold `M` and `W` are drawn with
counters narrower than a pixel at the artist line's size, so the panel filled
them in.
