# MapForge, instructions for the AI agent

This folder is a tool for drawing Space Station 14 maps (ships, stations, ruins) as text and looking at the result as a picture,
without starting the game. You are the one who uses it. All commands run in a shell.

## Setup, once

1. `python --version` (3.9 or newer; on Windows it may be `py`), then `python -m pip install pyyaml pillow`.
2. The tool needs the game's source folder, the one with `Resources/Prototypes` in it. If this folder lies inside of it (for example
   `Tools/MapForge`), it is found by itself. Otherwise say it once: `python mapforge.py find thruster --root "C:\path\to\repo"`.
3. Test: `python mapforge.py go plans/dsm_lancer.yml`. The first run reads all prototypes and maps, up to a few minutes. Later ones take a second.
   If the example names prototypes this fork doesn't have, it reports unknown ids. That is no fault of the tool, go on with your own plan.

## Then, for every map

1. Read `AI_GUIDE.md` (plan format, commands, how a good ship is built) and `LESSONS.md` (mistakes made before you).
2. Read the card in `STYLES.md` that fits the request. It is made from the maps of this repository on the first run.
   The faction names in the guide (DSM, NCWL, ...) are from the fork the tool was made for, use what exists here.
3. Write `plans/<name>.yml`, run `python mapforge.py go plans/<name>.yml`, fix what it reports.
4. **Open the pictures `out/<name>.main.png` and `out/<name>.wires.png` and look at them**, every round. Codex: use your image viewing tool.
   If you can't view images, use `python mapforge.py show` and the check report, and tell the user that you couldn't see the result.
5. The map is `out/<name>.map.yml`. Copy it into `Resources/Maps/...` only when the user wants it in the game.
   `python mapforge.py register plans/<name>.yml` prints prototypes as a starting point; `stationProto` and the vessel fields differ
   between forks, compare with an existing ship first.
6. Leave what you learned with `python mapforge.py note bad|good|tool "..."`.

Don't write or edit map yaml by hand, and don't change `STYLES.md`.
