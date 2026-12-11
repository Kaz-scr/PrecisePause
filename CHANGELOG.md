# Changelog

## 3.8.0 (pre-release)
- Reads the backpack % from the Pollen bar (~30 times a second).
- New: only pause when the backpack is at least a set % full (default 50 %).
- New: optional Micro-Converter key, used once per fill at a set % (default 75 %).
- New defaults, from real runs: ignore buff changes for 7 s after a pause (was 20 s), pause only
  when the backpack is at least 30 % full (was 50 %), use a Micro-Converter at 100 % (was 75 %).
  Existing installs keep their saved settings.

## 3.7.0
- New: quiet period. After a pause, buff changes are ignored for 20 s (adjustable).
- Unpauses with Revolution's same Pause/Resume button instead of a separate Start button.

## 3.6.0
- Faster and lighter: only your search area is captured; about 0.4 ms of CPU per check.

## 3.5.0
- Pauses about 5 ms after the game shows the change; up to 144 checks a second.

## 3.4.0
- Pauses with a background click on Revolution's button (no window pop-up), with no lag spike.
- Catches stacks at x8-x10 and small renewals.
