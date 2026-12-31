# MapForge

**Makes Space Station 14 maps readable and visible for AI, so it can design better ones.**

An SS14 map file is thousands of lines that an AI can't make sense of. MapForge turns the map into a simple text drawing
and a picture. The AI can read it, see what it built, find its mistakes and fix them. At the end you get a real map file
for the game.

![DSM Lancer, the example ship](out/dsm_lancer.main.png)

## What it does

- Builds a finished `.map.yml` from a readable text plan
- Renders the map, and a second picture with cables and pipes
- Checks power, atmosphere, airtight rooms, doors and engines
- Lays HV, MV and LV cables by itself
- Counts style cards from the existing maps of your codebase, so new maps fit in
- Imports real maps as plans, and cuts single rooms out of them
- Keeps lessons in a file, so the next AI doesn't repeat the same mistakes

## Setup

You need Python 3.9 or newer and the **source code** of an SS14 codebase (the folder with `Resources/Prototypes` in it).
The game launcher alone is not enough.

1. Put this folder into the codebase, for example as `Tools/MapForge`.
2. In this folder, run:

   ```
   python -m pip install -r requirements.txt
   python mapforge.py go plans/dsm_lancer.yml
   ```

The first run reads all prototypes and maps and can take a few minutes. If the folder lies somewhere else, name the codebase
once: `python mapforge.py find thruster --root "C:\path\to\repo"`.

The example was made for the Eclipsion / HULLROT codebase. Other forks may report unknown ids for it, that is expected.

## Use it with an AI

Open the codebase in an AI agent that can read files and run commands (Claude Code, Codex, Gemini CLI, Copilot, ...) and write:

> Read Tools/MapForge/AGENTS.md and follow the steps in it.
> Design this map for me: a medium mining ship for a crew of 4. Show me the picture when you are done.

Results are much better if the AI can also look at images. Point at things by the column and row numbers on the picture:
"the room at 7,18 is too big".

Tips:

- Say what the ship is for, how many people it carries and which faction it belongs to.
- Say "write that down" when the AI should remember something. It goes into `LESSONS.md`, and the next AI reads it.
- The finished map is `out/<name>.map.yml`, the pictures are `out/<name>.main.png` and `out/<name>.wires.png`.

## Commands

| Command | What it does |
|---|---|
| `go plan.yml` | build, check and render, the one you want most of the time |
| `find "words"` | search prototypes by name |
| `sheet "words" -o s.png` | show what they look like |
| `import Map.yml` | turn a real map into a plan |
| `cut Map.yml 4,10 12,14 -o rooms/x.yml` | take one room out of a map |
| `check Map.yml`, `render Map.yml` | also work on existing maps |
| `register plan.yml` | print prototypes for adding the map to the game |

The plan format and all details are in [AI_GUIDE.md](AI_GUIDE.md).

## Before you share a map

Many SS14 servers and projects don't accept AI-made work. Check their rules first, and go over the map yourself before you submit it.

## License

Copyright (c) 2026 MapForge contributors. Licensed under [AGPL-3.0-or-later](LICENSE).
Game sprites and map parts in the examples belong to their authors, see [NOTICE.md](NOTICE.md).
