# Architecture

Status: **MVP implemented.** This document describes the design as built. Facts about Roam are cited at commit [`a8d9ad6`](https://github.com/Preponderous-Software/roam/tree/a8d9ad6bc819d02195d047b103b96eb56d55063c); `R/` below is shorthand for `https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/`.

## Overview

roam-usd has two front doors and one back end:

- **`roam-usd export <save>`** reads a Roam world that already exists on disk (or a browser save bundle) and writes a USD stage.
- **`roam-usd generate --seed N`** asks Roam's own world generator to create a world from a seed, has it written in Roam's normal save format, and then hands that save to the exact same exporter.

The single contract between roam-usd and Roam is **Roam's on-disk save format**. Everything downstream of the save reader is independent of Roam's code.

```mermaid
flowchart LR
    subgraph roam_side["Roam (Preponderous-NC, NOT in this repo)"]
        GAME["Roam game\n(desktop / text / Pyodide)"]
        CHECKOUT["User's local Roam checkout\nat a known commit"]
    end

    subgraph usd_side["roam-usd (MIT, this repo)"]
        DRIVER["generate: seed driver\n(subprocess, imports Roam\nfrom the checkout at runtime)"]
        READER["save reader\n(stdlib json only)"]
        MODEL["WorldModel\n(plain dataclasses)"]
        CATALOG["entity catalog\n(class -> category, shape, colour)"]
        WRITER["USD stage writer\n(usd-core / pxr)"]
    end

    GAME -- "saves/&lt;world&gt;/rooms/room_x_y[_z].json\nplayerLocation.json" --> READER
    GAME -- "browser: roam-saves-&lt;date&gt;.json" --> READER
    CHECKOUT -. "sys.path + cwd only" .-> DRIVER
    DRIVER -- "temp save dir +\nroam-usd-manifest.json" --> READER
    READER --> MODEL --> WRITER
    CATALOG --> WRITER
    WRITER --> OUT[".usda / .usdc stage\n(usdview, Blender 4.1+)"]
```

## Components

### 1. Save reader (`roam_usd.save`)

Reads a Roam save directory into an in-memory `WorldModel`. Pure Python, standard library only. It never imports Roam.

What a save directory contains (at `a8d9ad6`):

| File | Written by | Used by roam-usd |
| --- | --- | --- |
| `rooms/room_<x>_<y>.json` (surface, `z == 0`) and `rooms/room_<x>_<y>_<z>.json` (caves, `z < 0`) | `Config.getRoomFilePath` ([`R/src/config/config.py#L366-L373`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/config/config.py#L366-L373)), `RoomJsonReaderWriter.generateJsonForRoom` ([`R/src/world/roomJsonReaderWriter.py#L109-L185`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/world/roomJsonReaderWriter.py#L109-L185)) | Yes — the world itself |
| `playerLocation.json` (`roomX`, `roomY`, `roomZ`, `locationId`; `roomZ` is read with a default of 0 for older saves) | `WorldScreenPersistence` ([`R/src/screen/worldScreenPersistence.py#L35-L66`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/screen/worldScreenPersistence.py#L35-L66)) | Yes — player marker |
| `tick.json` | `TickCounter` | Yes — recorded as stage metadata |
| `playerAttributes.json`, `playerInventory.json`, `stats.json`, `goals.json`, `codex.json` | various | Not in MVP |
| `roompngs/`, map PNGs | `MapImageGenerator` | No |

A room file holds: `backgroundColor` (a Python tuple rendered as a string, e.g. `"(203, 134, 61)"`), `x`, `y`, optional `z` (absent means 0 in older saves), `name`, `id`, `livingEntityIds`, `creationDate`, and `grid` with `columns`, `rows` and a flat list of `locations`. Each location has integer `x`, `y` and an ordered list of `entities`, each with at least `id`, `entityClass`, `name`, `creationDate`, `environmentId`, `gridId`, `locationId`, plus class-specific fields (`energy`, `tickCreated`, `tickLastReproduced`, `imagePath`, `tickPlanted`, `storedInventory`, `npcMode`, `npcInventory`) — see `generateJsonForEntity` ([`R/src/world/roomJsonReaderWriter.py#L156-L185`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/world/roomJsonReaderWriter.py#L156-L185)).

Reader rules:

- **Grid size is read from each file** (`grid.columns` / `grid.rows`), never assumed to be 17.
- **The file's contents, not its name, place a room.** When the coordinates in a room file disagree with its name, a warning is logged and the contents win. Two files holding the same room are an error, as are a tile outside its grid and the same tile listed twice. A file in `rooms/` whose name is not a room file name is ignored with a warning.
- **`backgroundColor` is also accepted as a 3-item list**, besides Roam's string form; each channel must be an integer from 0 to 255.
- **`playerLocation.json` and `tick.json` are optional.** Without them the stage has no player marker or `roam:tick`, and `info` prints `Player: not recorded` and `Tick: unknown`. When present they must be valid: a malformed one is an error, like a malformed room file.
- **`roomType` is read when present, `unknown` otherwise.** At the pinned commit `Room.roomType` exists only in memory ([`R/src/world/room.py`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/world/room.py)) and `generateJsonForRoom` does not write it; persisting it in room files is proposed upstream in [roam#601](https://github.com/Preponderous-Software/roam/issues/601). The reader takes the biome from a room file's `roomType` field when it is present and records `unknown` when it is absent (every save written before that change) or null; any other non-string or blank value is an error. It never guesses a biome from a room's contents. For generated worlds the driver also records each room's type in the manifest, which is used when the room file has no `roomType`.
- **`Player` entity records are skipped**, matching Roam's own loader ([`R/src/world/roomJsonReaderWriter.py#L235-L238`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/world/roomJsonReaderWriter.py#L235-L238)); the player marker comes from `playerLocation.json`.
- **Unknown `entityClass` values do not fail the export.** They are kept with their class name and rendered with a fallback prototype, with one warning per class.
- **Entity order within a location is preserved**; it drives vertical stacking.
- **A roomless save reads as a world with zero rooms**, in both forms: a folder whose `rooms/` holds no room files and a bundle world with no room files. `info` reports it as `Rooms: 0`, and `export` rejects it with an error instead of writing an empty stage. A folder with no `rooms/` directory at all is still an error, because it may not be a save folder; a bundle cannot record an empty directory, so a bundle world has no such case.
- The reader is a fresh, independent implementation of the field list above. It does not copy or vendor `R/schemas/room.json`.

**Browser save bundles.** The Pyodide build's **Saves** button downloads one JSON document, `{"format": "roam-saves", "version": 1, "game": "roam", "exported": "...", "files": {"/saves/<world>/<path>": <content>}}`, where JSON saves are stored as strings and binary files as `{"base64": ...}` ([`R/web/saves.js#L18-L26`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/web/saves.js#L18-L26)). The reader accepts `format` `roam-saves` at `version` 1 and rejects anything else, lists the worlds in a bundle and reads one (`--world <name>`) through the same code path as a directory. `--world` may be left out for a bundle holding one world, is required for a bundle holding several, and is an error for a save folder. `info <bundle>` lists every world: one that cannot be read is reported as `unreadable` on its own line, with the reason, and the listing still exits 0. Naming that world with `--world` fails as usual.

### 2. Seed driver (`roam_usd.generate`)

Produces a save directory from a seed by running **Roam's own generator**, so generated worlds are exactly what Roam would make — not an imitation.

- Runs as a **subprocess** using an interpreter the user names (`--roam-python`, default: the current one) with the user's Roam checkout (`--roam <path>`) as working directory and `<path>/src` on `sys.path`. The driver is started as `python -I -B _driver.py …`, so neither roam-usd's own package directory nor user site-packages can shadow Roam's top-level modules, and no `__pycache__` is written into the checkout; Roam's logging is set to `LOG_LEVEL=ERROR` with no log file. The temporary save is deleted after export unless `--keep-saves` keeps it as `<out>/seed_<n>_save/`; an earlier kept save is replaced only once the new run has succeeded, and a folder of that name without a `roam-usd-manifest.json` stops the run before anything is generated. Roam's room loader opens `schemas/room.json` relative to the working directory ([`R/src/world/roomJsonReaderWriter.py#L63-L64`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/world/roomJsonReaderWriter.py#L63-L64)), and entities carry paths like `assets/images/grass.png`, so the checkout must be the working directory.
- The subprocess entry point (`roam_usd/_driver.py`) is roam-usd's own MIT code. It:
  1. calls `random.seed(seed)` once;
  2. builds Roam's `Map` with Roam's `NullRenderer` ([`R/src/rendering/nullRenderer.py`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/rendering/nullRenderer.py)) and a minimal stand-in for `Config` / `TickCounter` that points only at a temporary directory — so the user's real Roam config and saves are never read or written;
  3. calls `Map.generateNewRoom(x, y, 0)` for every room within `--radius` in a **fixed spiral order** starting at (0, 0), single-threaded (no `RoomPreloader`);
  4. unless `--no-home` is given, builds the starting home in (0, 0) with Roam's `StartingHomeGenerator`, as a new game would;
  5. for every generated room containing a `CaveEntrance`, generates the room below it (`z - 1`), down to `--cave-depth` (Roam's own limit is `DEEPEST_Z = -3`, [`R/src/screen/worldScreen.py#L86`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/screen/worldScreen.py#L86));
  6. writes each room with Roam's own `RoomJsonReaderWriter.generateJsonForRoom`, so the output is a genuine Roam save;
  7. writes `roam-usd-manifest.json`: a `format` marker and driver version, seed, seed mechanism, radius, cave depth, home flag, grid size, generation order, each room's `roomType` (`unknown` when Roam's room has none), Roam's commit SHA (from `git -C <checkout> rev-parse HEAD`, or `unknown`), Roam's `version.txt` (or `unknown` when it is missing or blank), and the Python version.
- **Why a subprocess:** Roam has its own dependencies (`structlog`, `jsonschema`, …, [`R/requirements.txt`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/requirements.txt)) and import-time expectations (working directory, top-level package names like `entity`, `world`, `config`). Isolating it keeps roam-usd's own environment clean and keeps the coupling to one documented seam. World generation was checked during planning to need neither pygame nor a display.
- **Once Roam has a seed.** A per-world seed, with generation drawing from a dedicated `random.Random(seed)`, is proposed upstream in [roam#600](https://github.com/Preponderous-Software/roam/issues/600). Once a Roam version provides it, the driver passes the seed through that setting instead of seeding the global `random` module (step 1), and keeps seeding `random` for older checkouts. The fixed, single-threaded generation order stays either way: a Roam seed reproduces a world only given the same generation order. roam#600 is not built at the pinned commit, so today the driver always seeds `random`; as a forward-compatible hook it also passes `seed=` to Roam's `Map` when that constructor accepts a `seed` parameter, and records which mechanism was used as `seedMechanism` (`global-random` or `roam-seed`) in the manifest and stage. The hook will be re-checked against roam#600's actual interface when it lands.
- **Determinism contract:** same seed + same Roam commit + same Python minor version + same flags ⇒ same world (tile contents, room types, colours). Entity/grid UUIDs are `uuid4` and are **not** reproducible; roam-usd never uses them in prim paths, and seeded stages omit `customData["roam:id"]`. A seeded stage's `customLayerData` holds the seed, seed mechanism (`global-random` or `roam-seed`), Roam commit and version, radius, cave depth and home flag — never paths, times or the Python micro version — so identical runs give byte-identical stages. The stage body can hold one kind of path: `generate` always resolves sprites against the checkout, so each sprite material records the sprite's absolute path there. Runs from clones at different paths therefore give the same world, but stages that differ in those texture paths.

### 3. Entity catalog (`roam_usd.catalog`)

A table, written for this project, mapping each `entityClass` to a category, a prototype shape, a height, and a flat display colour. Colours are chosen by hand for legibility, not sampled from Roam's art.

### 4. USD stage writer (`roam_usd.usd`)

Builds the stage with `pxr` (from `usd-core`). Writes text `.usda` by default (diffable); `--binary` writes binary `.usdc` instead, and the default output file name's extension follows the flag. A file name given to `export -o` must end in `.usda` (`.usdc` with `--binary`) or `.usd`, which takes either format; any other name is rejected before any work is done, and missing parent folders are created. (`generate -o` names a directory.) Output is deterministic: rooms and tiles are emitted in sorted order so the same input yields byte-identical `.usda`. The input includes the paths as given: `roam:savePath` is the save path as typed (`<bundle>#<world>` for a bundle world), and sprite materials hold absolute paths into the `--roam` checkout.

### 5. CLI (`roam_usd.cli`)

```
roam-usd export <save-dir | bundle.json> [--world NAME] [-o world.usda] [--binary] [--levels all|surface] [--roam <roam-checkout>] [--textures]   # --textures: post-MVP, not implemented yet
roam-usd generate --roam <roam-checkout> (--seed N | --seeds A..B|A,B,C) [--radius R] [--cave-depth D] [--no-home] [--binary] [-o out/] [--roam-python PYTHON] [--keep-saves]
roam-usd info <save-dir | bundle.json> [--world NAME]   # tick, rooms, levels, entity counts, player position; lists a bundle's worlds; no USD needed
```

`generate --seeds A..B` (or a comma list, `--seeds 1,5,9`, or a mix of both, `--seeds 1..3,7`; a seed listed twice is generated once; at most 10,000 distinct seeds per run, and no single range may span more) writes one stage per seed plus `index.usda`, which references every seed's stage laid out on a grid (the "contact sheet"). Each seed is referenced (by a relative path, so the folder can be moved) under `/Index/Seed_<n>` (`Seed_n<abs>` for a negative seed, e.g. `Seed_n2`) with `customData["roam:seed"]`; the index's `customLayerData` holds `roam:source = "seeds"`, `roam:seeds` (the seeds in order) and `roam:cellSize` (the grid cell's X and Y size); the grid has ⌈√N⌉ columns, rows run towards −Y, and every cell is the size of the largest world's bounding box plus a margin (10 %, at least 4 units), so no two worlds overlap. Each seed gets its own driver process, so worlds share no state, and each per-seed stage is byte-identical to a `--seed <n>` run with the same flags. A seed that fails stops the batch: the stages already written stay, and no `index.usda` is written.

`--binary` writes `.usdc` instead of `.usda` (for `generate`, every per-seed stage and the index). `--roam` on `export` names the user's Roam checkout that creature sprites are read from (see the mapping below); `generate` already has one. On `export` it must be a directory; on `generate` it must look like a Roam checkout (it has `src/world/map.py`). Either way anything else is an error. Without it, `export` still needs nothing from Roam and creature cards are left untextured.

`--levels surface` on `export` keeps only the rooms at `z = 0`. A save with rooms but none at the surface is rejected with an error and no file is written, as a roomless save is; the same save exports normally with `--levels all`.

## Roam → USD mapping

Stage settings: `upAxis = "Z"`, `metersPerUnit = 1`, one tile = 1 × 1 unit, `defaultPrim = /World`.

| Roam concept | Source in save | USD representation |
| --- | --- | --- |
| World / save | save directory or bundle world | `/World` (`Xform`); `customLayerData` holds `roam:source` (`save` or `seed`), `roam:savePath` or `roam:seed`, `roam:commit`, `roam:version`, `roam:tick` and `roam-usd:version` (each only when known); a seeded stage also holds `roam:seedMechanism`, `roam:radius`, `roam:caveDepth` and `roam:home` |
| Level (`z`) | room `z` (missing ⇒ 0) | `/World/Surface` for `z = 0`, `/World/Cave_1`, `/World/Cave_2`, … for `z = -1, -2, …`, and `/World/Level_<z>` for a `z` above 0; translated by `z × levelSpacing` (4 units per level) on Z, so every cave level sits under the surface in the same stage; `customData["roam:z"]` holds the level's `z` |
| Room (`x`, `y`) | `room_<x>_<y>[_<z>].json` | `/World/<Level>/Room_<x>_<y>` (`Xform`); negative coordinates written as `n<abs>` (e.g. `Room_n1_2`) because `-` is not valid in prim names; translated to `(x × columns, −y × rows, 0)`; `customData` holds the room's `roam:x`, `roam:y` and `roam:z` (and `roam:roomType`, below) |
| Room background | `backgroundColor` | `Room_…/Ground`: one quad `Mesh` covering the room, `primvars:displayColor` = background colour / 255 |
| Room biome | room file `roomType` when present ([roam#601](https://github.com/Preponderous-Software/roam/issues/601)); otherwise manifest `roomType` (generated worlds) | `customData["roam:roomType"]` on the room prim; `unknown` when neither source has it (e.g. saves written before roam#601), never inferred from contents |
| Tile | `grid.locations[]` with `x`, `y` | Not a prim. A tile is a position `(x + 0.5, −(y + 0.5))` in room space; screen-down `+y` in Roam becomes `−Y` in USD, matching Roam's `getUp` = `y − 1` ([`R/src/lib/pyenvlib/grid.py#L128-L132`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/lib/pyenvlib/grid.py#L128-L132)) and Roam's adjacent-room logic, where moving up is `roomY − 1` ([`R/src/screen/worldScreen.py#L770-L780`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/screen/worldScreen.py#L770-L780)) |
| Terrain / ground cover: `Grass`, `CaveFloor`, `WoodFloor`, `StoneFloor` | entity on a location | Instance in `Room_…/Tiles` (`PointInstancer`), thin slab prototype (height 0.1) |
| Solid terrain: `Stone`, `CoalOre`, `IronOre`, `GoldOre` | entity | Instance in `Tiles`, unit-cube prototype |
| Flora: `OakWood`, `JungleWood`, `Leaves` | entity | Instance in `Tiles`; trunk = tall narrow box, leaves = canopy slab raised above the ground |
| Static structures: `Fence`, `Bed`, `StoneBed`, `Campfire`, `Torch`, `GoldenLantern`, `Gravestone`, `CaveEntrance`, `CaveLadder` | entity | Instance in `Tiles`, one prototype each |
| Ground items: `Apple`, `Banana`, `ChickenMeat`, `BearMeat`, `Wheat`, `WheatSeed`, `Excrement` | entity | Instance in `Tiles`, small-cube prototype (scale 0.3) |
| Stateful structures: `Chest`, `IronChest`, `YoungCrop`, `MatureCrop` | entity + `storedInventory` / `tickPlanted` | Individual prim under `Room_…/Structures/<Class>_<tx>_<ty>` (with `_<k>`, the stack index, appended when that name is already taken on the tile) referencing the class prototype; `customData` holds `roam:entityClass`, `roam:id` (except in seeded stages), and either `roam:storedInventory`, the stored inventory as a class → count summary, or `roam:tickPlanted` |
| Creatures: `Bear`, `Chicken`, `Deer`, `Rabbit`, `Snake`, `Wolf`, `Npc` | entity with `energy`, `tickCreated`, `tickLastReproduced`, `imagePath` (+ `npcMode`, `npcInventory`) | Individual prim `Room_…/Creatures/<Class>_<tx>_<ty>_<k>`: a **sprite card** — a flat one-tile quad `Mesh` facing +Z, placed on top of the entities stacked below it on its tile (the `n`-th card on a tile a further `n` × 0.01 units up), textured with the creature's own sprite (see *Creature sprite cards* below); `customData` holds `roam:entityClass`, `roam:id` (except in seeded stages), `roam:energy`, `roam:tickCreated`, `roam:tickLastReproduced`, `roam:imagePath` and `roam:npcMode` (each when the save has it as a plain value), and `roam:npcInventory` as a class → count summary |
| Player | `playerLocation.json` (`roomX`, `roomY`, `roomZ` default 0, `locationId`) | `/World/Player` marker prim at the tile whose location `id` equals `locationId`, in room (`roomX`, `roomY`, `roomZ`), standing on top of that tile's entity stack; `customData` holds `roam:roomX`, `roam:roomY`, `roam:roomZ`, `roam:tileX`, `roam:tileY` and, except in seeded stages, `roam:locationId`. Omitted, with a warning, when that room or tile is not in the save, or when `--levels surface` leaves out the player's cave level |
| Entity stack on one tile | order of `entities[]` | Each entity sits on top of the previous one's height; order is preserved |
| Unknown entity class | any unrecognised `entityClass` | Instance of a magenta fallback cube; `roam:entityClass` recorded |

Per-room `PointInstancer` details: `prototypes` = only the classes present in that room (children of `Tiles/Prototypes`, each a referenced copy of a shared prototype in `/World/Prototypes`, which is an abstract `class` prim so the shared copies are never drawn on their own; each shared prototype carries its catalog category as `customData["roam:category"]`, and each per-room copy the class it stands for as `customData["roam:entityClass"]`), `protoIndices`, `positions`, and `ids` = `tileY × columns + tileX` × 16 + stack index (in the rare room with a tile stacked 16 or more entities high, the 16 becomes the next power of two above the tallest stack, recorded as `customData["roam:idStride"]` on the instancer, so ids never collide), which is stable and derived from coordinates, not UUIDs. Prim paths never contain Roam UUIDs; UUIDs are kept only as `customData["roam:id"]` on individual prims.

**Creature sprite cards.** Each creature card gets a `UsdPreviewSurface` material whose `UsdUVTexture` reads the creature's sprite from the user's own Roam checkout at export time: the save's `imagePath` (e.g. `assets/images/bear.png`) resolved against the checkout given with `--roam`, written into the stage as an absolute path. Each distinct `imagePath` gets one material, `/World/Looks/Sprite_<name>` (the PNG's file name without extension, made a valid prim name; `_2`, `_3`, … appended on a clash), with the `imagePath` recorded as `customData["roam:imagePath"]`, shared by every card that uses that sprite. Alpha from the PNG drives `opacity` so the card's transparent pixels are cut out. The sprite PNGs are never copied into this repository or its package. Without `--roam`, every card keeps the catalog's flat `displayColor`, with no warning. With `--roam`, a card whose sprite file is missing, or whose `imagePath` resolves outside the checkout (through `..`, an absolute path or a symlink), or that cannot name a file at all (it holds a NUL byte, or a name longer than the filesystem allows), also keeps its `displayColor`, and one warning is logged per such path.

**Textures (opt-in, post-MVP).** With `--textures` (which requires `--roam`), tile prototypes get a `UsdPreviewSurface` material whose `UsdUVTexture` points at the absolute path of the matching PNG inside the user's own Roam checkout (`assets/images/<lowerCamelClass>.png`, e.g. `OakWood → oakWood.png`). Nothing is copied into roam-usd's repository or package; whether a texture is copied into the *output folder* is the user's choice (`--copy-textures`).

## License boundary

Roam is released under the [Preponderous Non-Commercial License (Preponderous-NC)](https://github.com/Preponderous-Software/preponderous-nc-license/blob/main/LICENSE.md), which is source-available and **not** an OSI open-source license. roam-usd is MIT. To keep the MIT repository clean:

1. **No Roam source code** is copied, vendored, or pasted into this repository — not modules, not snippets, not the JSON schemas in `R/schemas/`. The save reader is an independent implementation of a documented data layout.
2. **No Roam assets** (the PNGs in `R/assets/images/`) are committed or packaged. Creature sprites and (post-MVP) tile textures are referenced from a checkout the user already has, at export time, only when that checkout is given.
3. **No Roam save files** generated by Roam are committed as test fixtures. Unit-test fixtures are small, hand-written JSON files authored for this repository. Tests that need real Roam output clone Roam at a pinned commit during CI into an ignored directory.
4. **Roam is never a package dependency.** It is not listed in `pyproject.toml`. (The `roam` name on PyPI belongs to an unrelated project.) The seed driver imports Roam's modules at runtime only from a checkout path the user supplies, in a separate process.
5. **Consequence for users:** exporting your own saves needs nothing from Roam. Using `generate` runs Roam's code, so that use is governed by Roam's license (non-commercial use is permitted by it); roam-usd's README says so plainly.

This boundary is the main reason the save format, not Roam's Python API, is the contract.

## Integration decision: standalone save reader, with an optional Roam-driven generator

| Option | Coupling | License | Verdict |
| --- | --- | --- | --- |
| A. Standalone reader of Roam saves | Only to the save format, which Roam already keeps backward compatible (e.g. legacy `room_x_y.json` names kept for `z = 0`, missing `z` read as 0) | Clean: no Roam code involved | **Core of the tool** |
| B. Import Roam's modules (`Map`, `RoomJsonReaderWriter`) in-process for everything | Tight: Roam's import layout, working-directory assumptions, dependency set and class names all become roam-usd's API | Every use of roam-usd would execute NC-licensed code in-process | Rejected as the main path |
| C. Re-implement Roam's generator in roam-usd | None at runtime, but silently drifts from the real game | Re-implementing it closely risks being a derivative of NC code | Rejected |
| D. Use Roam's REST API (`restEnabled`) | Needs a running game; endpoints return summaries, not full tile data ([`R/src/api/restApiServer.py`](https://github.com/Preponderous-Software/roam/blob/a8d9ad6bc819d02195d047b103b96eb56d55063c/src/api/restApiServer.py)) | Clean | Possible future "live" mode, not MVP |

Chosen: **A, plus B confined to the seed driver** — the only place where running Roam's real code is the point, isolated in a subprocess that produces a standard save.

## Dependencies

| Dependency | Version | Why |
| --- | --- | --- |
| Python | ≥ 3.10, < 3.15 (CI: 3.10–3.13; Roam's own CI uses 3.12) | `usd-core` 26.8 declares `>=3.9,<3.15` |
| [`usd-core`](https://pypi.org/project/usd-core/) | `>=26.3,<27` (26.8 current at time of writing, released 2026-07-20) | `pxr.Usd`, `UsdGeom`, `UsdShade`, `Sdf`, `UsdValidation` (stage checks; `UsdUtils.ComplianceChecker` is not shipped in usd-core 26.x) |
| `pytest` | ≥ 8 (dev) | tests |
| `ruff` | dev | lint/format |
| Roam checkout (optional, `generate` only) | any commit; integration tests pin `a8d9ad6bc819d02195d047b103b96eb56d55063c` | real world generator |
| Roam's runtime deps (optional, in the `--roam-python` env) | per `R/requirements.txt` (`structlog`, `jsonschema`, …); pygame not needed for generation | imported by Roam's world modules |

Viewers (not dependencies): `usdview` (ships with full OpenUSD builds, not with `usd-core`), Blender ≥ 4.1 (USD point-instancer import added in 4.1 per its [release notes](https://developer.blender.org/docs/release_notes/4.1/pipeline_assets_io/)).

## Testing strategy

- **Reader unit tests** against hand-written fixtures: surface + cave rooms, missing `z`, a room with `roomType` and one without (→ `unknown`), negative coordinates, unknown entity class, `Player` record skipped, non-17 grid size, malformed file → clear error naming the file.
- **Catalog tests:** every class Roam's loader knows at the pinned commit has an entry (the list is checked by the integration job, not copied into unit tests); unknown → fallback.
- **Writer tests:** build a stage from a small `WorldModel`; assert prim paths, `PointInstancer` array lengths agree (`protoIndices`, `positions`, `ids`), instance counts per class equal entity counts per class, coordinates of known tiles, `customLayerData` keys. Golden `.usda` files under `tests/golden/` (byte comparison; regenerated deliberately with `pytest --update-golden`).
- **Stage validity:** every produced stage opens with `Usd.Stage.Open` and passes every validator registered with `pxr.UsdValidation` (what `usdchecker` runs; `UsdUtils.ComplianceChecker` is not shipped in usd-core 26.x) with no errors (`roam_usd.validate`).
- **Integration (CI job `Roam integration (pinned Roam)`, opt-in locally with `pytest -m roam` and `ROAM_USD_ROAM_CHECKOUT=<checkout>`, optionally `ROAM_USD_ROAM_PYTHON=<interpreter with Roam's requirements>`):** clone Roam at the pinned SHA into an ignored directory, install its requirements, and run five tests: `generate --seed 1` twice and `--seed 2` once (radius 1), asserting the seed 1 stages are byte-identical and seed 2's differs; a save the driver made, exported through `roam-usd export` and validated, with the room types and seed metadata checked against its manifest, to exercise the `export` path on genuine Roam output; every entity class Roam's loader knows, plus every class in a radius 2 world, present in the catalog; `generate --seeds 1..4 --radius 1` writing four stages and a non-overlapping `index.usda`, with seed 3's stage byte-identical to a `--seed 3` run (acceptance criterion 7); and a `generate` run leaving the Roam checkout's `git status` unchanged.
- **Viewer smoke check:** headless Blender through the `bpy` 4.2 wheel (Python 3.11): `scripts/blender_check.py` imports a stage with `bpy.ops.wm.usd_import` and reports levels, grounds, instancers, creature cards, structures, the player and loaded sprite images; `pytest -m blender` (CI job `Blender import smoke (bpy 4.2)`) asserts on that report. `bpy` runs in its own process, never alongside usd-core's `pxr`. `usdview` is not in usd-core, so it stays a documented manual check before each release (README § Checking the output in viewers).
- **USD asset gate (workflow `USD asset gate`):** [usd-asset-gate](https://github.com/Preponderous-Software/usd-asset-gate), pinned to a commit, runs OpenUSD's validators plus the house rules in `.usd-asset-gate.yml` (`metersPerUnit = 1`, `upAxis = "Z"`, a file-size cap) on the USD files committed to the repository, today the golden stage `tests/golden/basic.usda` (job `committed stages`; a pull request checks only the USD files it changes) and on stages CI writes with roam-usd itself — the fixture save, a browser bundle world as `.usdc`, and `generate --seeds 1..2` against Roam at the pinned SHA (job `generated stages`).

## Decisions

Recorded 2026-10-17. Items 1–4 resolve questions previously listed under Open questions.

1. **Seed support upstream: proposed to Roam.** A per-world seed, with world generation (`Map`, `RoomFactory` and the vendored grid library) drawing from a dedicated `random.Random(seed)`, is filed as [roam#600](https://github.com/Preponderous-Software/roam/issues/600), with backward-compatible loading of existing saves required. The seed driver uses Roam's seed once a Roam version provides it, and seeds the global `random` module until then ([§ Seed driver](#2-seed-driver-roam_usdgenerate)). Even with a Roam seed, a world is reproducible only given the same room generation order.
2. **Biome: saved `roomType`, else unknown.** Persisting each room's `roomType` in its room file is filed as [roam#601](https://github.com/Preponderous-Software/roam/issues/601), with backward-compatible loading of existing saves required. roam-usd reads the field when present and shows the biome as `unknown` for older saves; it does not infer biomes from room contents.
3. **Creatures render as sprite cards:** flat quads textured with Roam's own sprites, read from the user's Roam checkout at export time and never copied into this repository ([mapping](#roam--usd-mapping)).
4. **Caves are stacked below the surface in one stage**, 4 units per level (`Cave_1` at Z = −4, `Cave_2` at −8, …), rather than exported as separate stages or layers.
5. **Output format:** `.usda` by default; `--binary` writes `.usdc`.

## Open questions

1. **Schema drift.** `roomZ` is written to `playerLocation.json` but is not listed in `R/schemas/playerLocation.json`; roam-usd treats Roam's writer code, not its schemas, as the source of truth. Should roam-usd track a list of "known fields" per Roam version and warn on unexpected ones?
2. **Driver stand-ins.** The driver needs a `Config`-like object for `Map`. Duck-typed stand-in (decoupled, but breaks silently if Roam's `Map` starts calling new methods) vs. Roam's real `Config` (reads the user's Roam config, and `Config.ensureUserConfigExists` may create one in the user-data directory). Current choice: stand-in, with the integration test as the tripwire.
3. **Texture naming.** Living entities store their `imagePath` in the save, but static entities' image paths live only in Roam's code. At the pinned commit, all 31 non-living classes in the save format have a PNG named after its class in lowerCamel case (`OakWood → oakWood.png`). Is that convention stable enough to rely on, or should textures stay a post-MVP feature?
