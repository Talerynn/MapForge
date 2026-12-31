# Lessons

Left by the AIs that drew maps before you. Read all of it before you draw, it is short on purpose.
Add with `python mapforge.py note bad|good|tool "one sentence"`. The rules for notes are in AI_GUIDE.md.

## Don't
- No cable of any kind, lv included, connects across the side a CableTerminal faces. An lv line through the terminal and the SMES is cut there and half the machines stay dark; go around, or use auto.
- A machine hangs on the nearest lv cable, even a dead one. Don't leave single lv pieces lying around.
- Pipes drawn one tile past the last vent leave a loose end. The line ends next to the vent, or under it.
- Where a supply and a waste line cross, both have to run straight. A bend or T there mixes them.
- With mirror, a console or generator off the middle line comes out twice. Those belong under once.
- No thrusters outside the armour, and a medium ship does not need seven at the back. Four in two nacelles, side ones sunk into notches.
- Avoid armour two tiles thick. Inner wall and hull share one wall.
- Don't draw a ship without a purpose. Pick a role before the first wall and let one room and the weapons show it.
- Avoid hulls that only get wider from nose to stern. Give them a waist and pods.
- Avoid one big square engine room with devices spread around. Split it: generators in a pod, SMES and substation in a closet, gas in a closet.
- No random hazard stripes. Every stripe needs a gun, a blast door or a machine under it.
- The power source should be visible. Use BoriaticGeneratorEinsteinShuttle or an AME, not GeneratorBasic15kW.
- Feedback can be about an older version. Ask which picture it is about, and improve that version instead of starting over.

## Do
- Put the GasPort at the end of the supply line and the AirCanister on the same tile as the port.
- Engine room order that works first time: SubstationBasic, SMESBasic, CableTerminal side by side, generators further along, auto: [hv, mv, lv].
- suzerain is one of the best examples for tiles and placement. Render it before drawing a DSM ship: python mapforge.py render Resources/Maps/_Crescent/Shuttles/DSM/suzerain.yml
- A gun house in front of the bridge with windows between, blast doors to a channel between two nose arms, and buttons linked to both, worked in game at the first try (dsm_lancer).
- Supply line down the corridors, waste line inside the wall next to it with a GasPassiveVent on a Lattice tile outside: they only cross at right angles.
- The layout of dsm_lancer works well: gun house and bridge in the middle, passages on both sides, cross corridor and two engine pods.

## Tool
- Decals with a letter for a side don't all mean the same thing by it (WarnLineS is a vertical stripe). Look at the picture after placing the first one.
- The picture shows things as they are at round start, without lighting. Dark corners don't show, count the lights.
