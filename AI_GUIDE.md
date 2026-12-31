# MapForge guide for AIs

You draw a map as text, run one command, look at two pictures and a list of mistakes, fix, repeat.
Read this file, then `LESSONS.md` (mistakes others already made), then the one card in `STYLES.md` for the
kind of map you were asked for. That is enough: don't go through the real maps or prototypes for examples,
the cards are counted from all of them.

## The loop

1. `python mapforge.py go plans/<name>.yml` (under a second; the very first run reads all prototypes, about a minute)
2. Fix every `error`. Fix `warning`s unless you can say why it is wanted.
3. **Open `out/<name>.main.png` and `out/<name>.wires.png` and look.** No errors only means it works, not that it looks good.
   Zoom in with `render plan.yml --crop 3,4,12,10 --px 48 -o out/zoom.png`.
4. Repeat until both are right. Three to five rounds is normal.
5. Before you finish, leave what you learned (see "Leaving notes").

The finished map is `out/<name>.map.yml`. Never write or edit real map yaml by hand.

## Order of work

0. **Decide what the ship is for** and write it at the top of the plan: attack, support, cargo, transport, mining, science. If the
   request doesn't say, pick one and tell the user. The role decides the biggest room, the weapons and the shape. A ship you can't
   name the job of is not finished.
1. Write down the rooms that job needs, their rough size, and which ones touch. Circulation first: short passages that reach every
   room, or rooms people walk through. `plans/dsm_lancer.yml` has two passages and a cross corridor, a good layout to start from.
2. Hull and rooms with walls and doors only. Run, look at the silhouette. Fix the shape now, later it costs more.
3. Power, air, engines. Run until there are no errors.
4. Furniture, one room at a time, crop and look at each.
5. Lights, trim decals, signs, small stuff, wear.

Big maps (over about 40x40): one plan per section, joined with `stamps`.

## Plan format

Column 0, row 0 is the **top left**. x grows right, y grows **down**. Every coordinate you write and every number
on the pictures and in the messages is `column,row`. North is up.

```yaml
id: DsmLancer                # letters and digits, also the station id
name: "DSM Lancer"
mirror: odd                  # optional: draw the left half only. odd = last column is the middle, even = it is doubled

legend:                      # one character = a tile and what stands on it. '.', '+' and space are taken
  "#": "Plating + WallReinforcedDSM"
  "W": "Plating + Grille + ReinforcedPlasmaWindow"
  "_": "FloorDark"
  "D": "FloorDark + AirlockCommandLockedDSM"
  "S": "FloorDark + AirlockShuttle@W"

layers:                      # '.' is nothing. All layers have the same size, all rows the same length
  hull: |-
    ####
    #__D
    ####
  supply: |-                 # hv mv lv = cables, supply (blue) waste (red) pipes (grey) = pipes. Draw them with '+',
    ....                     # the shape of every pipe is worked out, vents and scrubbers next to a '+' join in
    .++.
    ....

draw:                        # optional, done on top of hull in this order. Easier than counting characters.
  - "room # _ 0,0 9,6"       # needs size: [width, height] if there are no layers
  - "line # 5,0 5,6"         # rect, fill, line (many points), put
  - "hv: line + 2,3 8,3"     # another layer

auto: [hv, mv, lv]           # lays these cables for you: generators > terminal > SMES > substations > APCs > machines
rooms:                       # two corners. Named on the picture, and checked for being airtight
  Bridge: 5,1 11,4
things:                      # several per line. No @ = turned the way mappers do it (lights, APCs, alarms, vents). @N @E @S @W or degrees
  Poweredlight: "4,6 3,15"
  ChairPilotSeat: "8,2@N"
  Pen: "4.3,2.2"             # fractions are allowed, whole numbers are the middle of a tile
decals:                      # Name#colour, Name#colour!z
  "BrickTileSteelLineW#D381C996": "7,6 7,7"
draw_once:                   # draw lines after mirroring, to make one side different
  - "fill , 17,13 18,14"
once:                        # like things, but after mirroring, with columns of the whole ship
  ComputerShuttle: "8,1@S"
clear: "12,8"                # takes loose things off these tiles after mirroring
stamps:                      # other plans pasted in, for rooms that are used again
  - {file: rooms/dsm_crew_quarters.yml, at: [3, 3]}
links:                       # signals
  - "3,4 -> 5,6 6,6: Pressed>Toggle"
```

What `@` means: where the thing **faces**. A chair `@N` looks up. A thruster **pushes** where it faces and blows out the
other side, so the ones at the back (bottom) are `@N` with space below them.

## Commands

| | |
|---|---|
| `find "words"` | ids by name or description |
| `sheet "words"` or `sheet Id Id` | picture of what they look like, `-o file.png`. Look before you use something you don't know |
| `tiles floor -o t.png` | tile ids and what they look like |
| `habits Id` | on the wall or in front of it, facing where |
| `style Shuttles/DSM` | a longer style card for any part of a map path |
| `import Map.yml` | a real map as a plan. It keeps `base:`, so everything you don't touch survives with its links and contents |
| `cut Map.yml 4,10 12,14 -o rooms/x.yml` | one room out of a real map, to stamp |
| `check Map.yml`, `render Map.yml` | works on real maps as well |
| `register plan.yml` | the vessel and gameMap prototypes to add |

## Ships: how the good ones are built

From suzerain, laelaps, sunesis, praetorian, torturer. `plans/dsm_lancer.yml` does all of this in a medium size, read it once.

- **Silhouette in sections, not a triangle or a box.** Nose arms, a crew section, a waist, a wider engine section. The outline goes in *and*
  out again. Steps of different length, corners rounded with `WallPlastitaniumDiagonalCurved` on Lattice.
  The curve only draws clean if the tile diagonally inside of it is a floor.
- **Engines live in nacelles.** The main ones at the end of a pod with its own hull, set back one tile so the walls reach past them. Side
  and front ones sit in a one tile notch with hull on both sides. Never on a bare tile outside the armour.
- **Few engines.** Back / each side / front: small 3-4 / 1-2 / 2, medium (150 to 480 tiles) 4 / 2 / 2, six at most, large 8-11 / 4 / 4.
- **Armour is one tile.** Where an inner wall meets the hull they are the same wall. If walls touch only walls, take the inner row out or make the room bigger.
- **Bridge in the middle**, behind the main gun or window, five consoles in one row against the front wall, chairs, holopad and WarpPointShip behind.
- **Engine space is small rooms, not a hall.** Generators in one pod (with fuel jugs beside them), SMES + terminal + substation in a closet, gas in another
  closet, gravity in the other pod. 2x3 to 4x3 each. Everything of one kind stands together.
- **Power you can see**: BoriaticGeneratorEinsteinShuttle (two tiles tall in the picture) or an AME. GeneratorBasic15kW looks like scrap, no ship uses it.
- **Guns** stand on a hardpoint (same tile): small ones on steps in the hull, the main one in a gun house behind blast doors that open to a clear channel.
- **Docks at the back in the middle or at the sides**, two airlocks, with a lobby (EVA dispenser, emergency lockers) before them.

### What fills a ship that works but looks bare (seen in suzerain, tried on dsm_lancer)

- Change the floor inside a room: wood where they sleep and tech maint at the door, `Catwalk` in the half of the gun house people walk on.
- `StairDark` where a passage meets the crew deck, catwalk stretches in passages: the ship gets levels.
- Inner windows (grille + window) from a passage or lobby into the bridge.
- `PoweredlightRed` in the gun house. Arms of the house (`PosterDSMValkenrathZehring`, `ImperialFlag`) next to important doors, small signs on closets.
- Every corner that isn't a way through holds something the room needs: dresser, tank, locker, charger on a table, crate.
- Lattice with catwalk and a railing between pods and the hull. One thing per wall tile, an alarm and a poster on the same tile overlap.

## What makes it look right

- **Shape first.** A rectangle is a warehouse. Step the hull in towards the nose, let engines and guns stick out, keep
  ships symmetric (`mirror`) but not the furniture (`once`).
- **Use the card.** Two or three floor tiles, one hull wall and one inner wall of that faction, its trim colour. A tile that is
  not on the card needs a reason.
- **Floor says what the room is.** Dark tiles in command, tech maint in engineering, wood in cabins, white in medical, plating behind walls.
- **Small rooms.** 2x2 to 4x3 on ships, only the bridge and a hold are bigger. An empty 2x2 area in a room means it is too big or not furnished. L and T shapes, a corner cut off by a closet or an engine
  notch, a niche without a door: those read as built, a 5x5 square reads as a placeholder.
- **No long hallway where nothing happens.** Up to eight tiles are fine if the passage has something: trim, a catwalk stretch, stairs, an inner window,
  things on the walls. Longer than that it needs a niche or a wider spot.
- **Furniture stands on walls** and leaves a clear way from every door. Group it: desk + chair + computer + lamp is a place, spread out it is litter.
- **Windows** where somebody would look out: bridge, lounge, airlock. Always grille + window on plating.
- **Light** about every 4 to 5 tiles along the walls, not in front of windows. Small or coloured lights where it should feel different.
- **Trim** one line of coloured decals along both edges of corridors and around the bridge and lobby. Hazard stripes only under a gun or
  at a door that crushes or vents, boxes only where a crate stands. A decal nobody can give a reason for goes.
- **Tell a story** with five to ten small things per room (mug, papers, toolbox, jacket), not with fifty.

## Don't

- Don't put floor or furniture on a tile a wall stands on, don't stack two walls.
- Don't lead cables and pipes by hand if `auto` can do it. Don't put a cable terminal without a SMES next to it.
- Don't leave out: APC per area, substation, generator, vents **and** scrubbers, an air source (GasPort + AirCanister), gravity, gyroscope,
  thrusters in all four directions, a docking airlock at the hull, lights, firelocks at doors between areas.
- Don't put a door where you can walk around it, or a room without one.
- Don't invent ids. `find` takes a second.
- Don't "fix" an imported map by redrawing it. Import, change the few things asked for, build.
- Don't change `STYLES.md`, it is made by `learn`.

## Leaving notes

The next AI starts from zero, `LESSONS.md` is all it gets from you. Before you finish:

- `python mapforge.py note bad "..."` something that went wrong **and what to do instead**
- `python mapforge.py note good "..."` something that worked and is worth doing again
- `python mapforge.py note tool "..."` something this tool gets wrong or can't do

One sentence each, with ids and numbers. Only what you saw happen, not guesses. Only what helps on **another** map.
The user telling you "that looks wrong" is the most valuable note there is, write it down word for word enough to be clear.
A note that is already there is counted up, not doubled. If the file gets over about 60 notes, merge the ones that say the
same. If a note turned out to be wrong, delete it.
