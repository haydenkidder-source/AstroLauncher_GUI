"""Infer snapshot attachment states for Astroneer format 52, using world actors only.

A loose item is a candidate, never proof of ground contact or live simulation.
See research/ATTACHMENT.md for the binary layout and calibration.
"""

import argparse
from collections import defaultdict
import csv
from pathlib import Path
import struct

from astro_gui.world.actors import actor_inventory, _same_file
from astro_gui.world.astro_save import _props, load_save


STATES = ("loose", "attached", "stored", "natural", "unknown")
_NO_PLACEMENT = 0xFFFFFFFF
_PARENT_COMPONENTS = {"SceneComponent", "StaticMeshComponent", "SkeletalMeshComponent",
                      "ChildActorComponent"}
_WORLD_SITES = ("AstroCorpse_Discovery_", "Astro_Pack_Discovery_", "WreckStation",
                "WreckageStation", "Wreckage_SmallShuttle_", "Wreck_SnailMissionHub_")


def _slots(data, names):
    """Decode one SlotsComponent.custom, including empty slots and its own parent.

    Each named slot has three parallel counted arrays. Only the first array
    contains object references. Reject a partial or unfamiliar layout as a unit.
    """
    offset = 0

    def integer():
        nonlocal offset
        value, = struct.unpack_from("<i", data, offset)
        offset += 4
        return value

    count = integer()
    if not 0 <= count <= (len(data) - 8) // 16:
        raise ValueError("invalid slot count")
    slots = {}
    for _ in range(count):
        key, n = integer(), integer()
        if not 0 <= key < len(names) or not 0 <= n <= (len(data) - offset) // 9:
            raise ValueError("invalid slot name or size")
        name = names[key]
        if name in slots:
            raise ValueError("duplicate slot name")
        slots[name] = [integer() for _ in range(n)]
        if integer() != n:
            raise ValueError("slot byte count mismatch")
        offset += n
        if integer() != n:
            raise ValueError("slot integer count mismatch")
        offset += 4 * n
    parent = integer()
    if offset != len(data):
        raise ValueError("unexpected slot trailer")
    return slots, parent


def _links(world, components):
    """Return incoming host links, decoded body slots and ambiguous targets."""
    actors, objects = world["actors"], world["objects"]
    incoming = defaultdict(list)
    parents, children, body, invalid = {}, {}, set(), set()
    for actor in actors:
        i = actor["object"]
        # Children index the actor table. Slot occupants index the object table.
        for _, row in actor.get("children", ()):
            if 0 <= row < len(actors):
                child = actors[row]["object"]
                if child == i or child in children:
                    invalid.add(child)
                children[child] = i
        records = components[i]["SlotsComponent"]
        if not records:
            continue
        try:
            record, = records
            slots, ref = _slots(record.get("custom", b""), world.get("names", ()))
        except (ValueError, struct.error, TypeError):
            invalid.add(i)
            continue
        if "Body Slot" in slots or "BodySlot" in slots:
            body.add(i)
        for name, targets in slots.items():
            for target in targets:
                if target in components and target != i:
                    incoming[target].append((i, name))
                else:
                    invalid.add(i)
        if ref != -1:
            obj = objects[ref] if 0 <= ref < len(objects) else {}
            host = obj.get("outer")
            if host in components and host != i and obj.get("type") in _PARENT_COMPONENTS:
                parents[i] = host
            else:
                invalid.add(i)

    links = {}
    for i in components:
        host = parents.get(i)
        if i in incoming:
            if len(incoming[i]) != 1 or incoming[i][0][0] != host:
                invalid.add(i)
                continue
            links[i] = ("slot", host, incoming[i][0][1])
        elif i in children:
            links[i] = ("child", children[i], None)
        elif host is not None:
            links[i] = ("parent", host, None)
        if i in children and host is not None and host != children[i]:
            invalid.add(i)
    return links, body, invalid


def _occupation(kind, host, slot):
    # Storage and mounts share one encoding. Use the immediate host and slot
    # role, even if that host is itself mounted or free-standing.
    if (host.startswith(("Storage_", "Astro_Pack_", "AstroCorpse_Discovery"))
            or slot in ("Input Slot", "InputSlot", "CanisterSlot", "Resource Out Slot")
            or slot.startswith("Resource Slot ")):
        return "stored", "high"
    if kind.startswith("ResourceNugget") or slot.startswith("ChildSlot"):
        return "stored", "medium"
    if host.startswith(("Platform_", "Breadboard_", "Rover", "Shuttle_", "Shelter_",
                        "LandingPad_", "GravitySphere_")):
        return "attached", "high"
    return "attached", "medium"


def _flag(records, name):
    values = [_props(record).get(name) for record in records]
    if any(value is True for value in values):
        return True
    if values and all(value is False for value in values):
        return False
    return None


def _one(parts, kind):
    records = parts[kind]
    return _props(records[0]) if len(records) == 1 else {}


def _valid_pad(objects, links, owner, pad):
    if type(pad) is not int or not 0 <= pad < len(objects):
        return False
    ref = _props(objects[pad]).get("OwnerComponent")
    return (type(ref) is int and 0 <= ref < len(objects)
            and objects[ref]["type"] == "ItemPad" and objects[ref].get("outer") == owner
            and links.get(pad, (None, None))[1] == owner)


def _state(row, parts, obj, relation, body, invalid):
    kind, host, slot = row["class"], row["host_class"], row["slot"]
    if invalid:
        return "unknown", "low", "Invalid or conflicting attachment data"
    if relation == "slot":
        state, confidence = _occupation(kind, host, slot)
        return state, confidence, f"Reciprocal slot on {host} ({slot})"
    if relation == "child":
        return "attached", "high", f"Child actor of {host}"
    if relation == "parent":
        return "attached", "medium", f"SlotsComponent parent on {host}"
    if row["procedural"] and row["runtime_generated"] is False:
        return "natural", "medium", "ProceduralPlacementSaveID set, bRuntimeGenerated=false"
    if kind == "NaturalLandingPad_C" or (
            row["buried"] and row["terrain_attached"] and kind.startswith(_WORLD_SITES)):
        return "natural", "medium", "World site class " + kind
    if kind == "TetherPost_C":
        placed = _one(parts, "TetherPostComponent").get("Placed")
        if placed is True and row["terrain_attached"]:
            return "attached", "high", "Placed and bIsAttachedToTerrain"
        return "unknown", "low", "Tether placement unconfirmed"
    if row["terrain_attached"]:
        return "attached", "high", "bIsAttachedToTerrain"
    if row["pad"] is not None:
        return "attached", "medium", "ItemPad.Pad and reciprocal OwnerComponent"

    lod = row["sleep_lod"]
    if (body and row["terrain_attached"] is False and row["buried"] is False
            and row["procedural"] is False and row["runtime_generated"] is True
            and _props(obj).get("IsMovable") is True
            and isinstance(_one(parts, "ItemComponent").get("ItemType"), str)
            and lod is not None and 0 <= lod < 255 and row["x"] is not None):
        confidence = "medium" if kind.startswith("ResourceNugget") else "low"
        return "loose", confidence, f"Movable, unslotted, terrain free, TerrainLODAtLastSleep={lod}"
    return "unknown", "low", "Insufficient attachment or physics evidence"


def classify_actors(save, inventory=None):
    """Return rows in actor_inventory order, with raw packed XYZ in centimetres.

    Pass the original, unfiltered inventory to reuse it. Confidence refers to
    the inferred state. Object and host indices are local to the world chunk.
    Procedural, buried and terrain flags remain available across state labels.
    """
    world = save.get("world", {})
    actors, objects = world.get("actors", ()), world.get("objects", ())
    if not actors:
        return []
    items = actor_inventory(save) if inventory is None else list(inventory)
    if len(items) != len(actors):
        raise ValueError("expected a complete world actor inventory")
    components = {}
    for actor, item in zip(actors, items):
        i = actor["object"]
        if (item["class"] != objects[i]["type"] or
                (item["x"] is not None and tuple(item[k] for k in "xyz") != tuple(actor["position"]))):
            raise ValueError("inventory must be in actor-table order")
        parts = components[i] = defaultdict(list)
        for _, ref in actor.get("components", ()):
            if 0 <= ref < len(objects) and objects[ref].get("outer") == i:
                part = objects[ref]
                parts[part["type"]].append(part)

    supported = save.get("format_version", 52) == 52
    links, body, invalid = _links(world, components) if supported else ({}, set(), set())
    complete = len(actors) == world.get("actor_count", len(actors))
    rows = []
    for actor, item in zip(actors, items):
        i = actor["object"]
        parts = components[i]
        relation, host, slot = links.get(i, (None, None, None))
        proc = _one(parts, "ProceduralStateComponent")
        placement = proc.get("ProceduralPlacementSaveID")
        runtime = proc.get("bRuntimeGenerated")
        procedural = None
        if type(placement) is int and _NO_PLACEMENT <= placement < 2**64 - 1:
            procedural = placement != _NO_PLACEMENT
        lod = _one(parts, "WorldGravity").get("TerrainLODAtLastSleep")
        pad = _one(parts, "ItemPad").get("Pad", -1)
        if pad != -1 and not _valid_pad(objects, links, i, pad):
            invalid.add(i)
            pad = -1
        row = dict(item, object=i, host_object=host,
                   host_class=objects[host]["type"] if host is not None else None,
                   slot=slot, pad=None if pad == -1 else pad, procedural=procedural,
                   runtime_generated=runtime if type(runtime) is bool else None,
                   terrain_attached=_flag(parts["TerrainPhysicsComponent"], "bIsAttachedToTerrain"),
                   buried=_flag(parts["TerrainPhysicsComponent"], "Buried"),
                   sleep_lod=lod if type(lod) is int else None)
        if supported:
            state, confidence, evidence = _state(
                row, parts, objects[i], relation, i in body and complete, i in invalid)
        else:
            state, confidence, evidence = "unknown", "low", "Unsupported world format"
        row.update(state=state, evidence=evidence, confidence=confidence)
        rows.append(row)
    return rows


def summarize_states(rows):
    """Count classified rows overall and for each raw actor class."""
    totals = dict.fromkeys(STATES, 0)
    classes = defaultdict(lambda: dict.fromkeys(STATES, 0))
    for row in rows:
        totals[row["state"]] += 1
        classes[row["class"]][row["state"]] += 1
    return {"total": sum(totals.values()), "by_state": totals, "by_class": dict(classes)}


def _metres(row):
    return tuple(row[k] / 100 if row[k] is not None else None for k in "xyz")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Infer world actor states. Loose items are candidates.")
    parser.add_argument("file", type=Path, metavar="FILE")
    parser.add_argument("--by-class", action="store_true", help="show counts by actor class")
    parser.add_argument("--state", choices=STATES, help="filter rows and CSV by state")
    parser.add_argument("--csv", type=Path, metavar="OUT", help="write selected actors in metres")
    args = parser.parse_args(argv)
    try:
        if args.csv and _same_file(args.file, args.csv):
            parser.error("input and output must be different files")
        save = load_save(args.file)
        if "actors" not in save.get("world", {}) or save.get("format_version") != 52:
            parser.error("expected a decoded format 52 world")
        world = save["world"]
        if len(world["actors"]) != world.get("actor_count", len(world["actors"])):
            parser.error("incomplete world actor table")
        rows = classify_actors(save)
        if args.state:
            rows = [row for row in rows if row["state"] == args.state]
        if args.csv:
            fields = ("object", "class", "label", "state", "confidence", "evidence",
                      "host_object", "host_class", "slot", "pad", "procedural", "runtime_generated",
                      "terrain_attached", "buried", "sleep_lod", "planet")
            with args.csv.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow((*fields, "x_m", "y_m", "z_m"))
                for row in rows:
                    writer.writerow([row[k] for k in fields] + list(_metres(row)))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    summary = summarize_states(rows)
    print(summary["total"], "actors (loose = candidate only)")
    print(" ".join(f"{state:>9}" for state in STATES))

    def counts(values):
        return " ".join(f"{values[state]:9}" for state in STATES)

    print(counts(summary["by_state"]), "total")
    if args.by_class:
        for name, values in sorted(summary["by_class"].items()):
            print(counts(values), name)
    if args.state or not args.by_class:
        print("\nObject  Class  State  Confidence  Planet  X Y Z (m)  Evidence")
        for row in rows:
            if row["state"] == (args.state or "loose"):
                xyz = " ".join("-" if n is None else f"{n:.2f}" for n in _metres(row))
                print(row["object"], row["class"], row["state"], row["confidence"],
                      row["planet"] or "-", xyz, row["evidence"])


if __name__ == "__main__":
    main()
