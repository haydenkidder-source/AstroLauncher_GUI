"""Read UE4 GVAS and Astroneer world snapshots with the Python standard library.

load_save returns private data, including player chunks. Use summarize for
dashboard data. Properties are ordered tag dicts (name, type, index, value
and type-specific metadata). Unknown values stay bytes. See research/FINDINGS.md.
"""

import argparse
from collections import Counter
import math
import struct
import zlib


MAX_SIZE = 256 * 1024 * 1024
SIGNATURE = bytes.fromhex("be40374aee0b74a3")
_NUMBERS = {
    "IntProperty": "i", "UInt32Property": "I", "Int8Property": "b",
    "Int16Property": "h", "UInt16Property": "H", "Int64Property": "q",
    "UInt64Property": "Q", "FloatProperty": "f", "DoubleProperty": "d",
}
_STRUCTS = {
    "Vector": "3f", "Rotator": "3f", "Vector2D": "2f", "IntPoint": "2i",
    "IntVector": "3i", "Quat": "4f", "LinearColor": "4f", "Vector4": "4f",
    "Color": "4B", "Guid": "4I", "DateTime": "q", "Timespan": "q",
    "AstroDatumRef": "3i",
}


def _inflate(stream, size):
    if size > MAX_SIZE:
        raise ValueError("declared size exceeds 256 MiB")
    decoder = zlib.decompressobj()
    output = bytearray()
    while not decoder.eof:
        block = stream.read(65536)
        if not block:
            raise ValueError("truncated zlib stream")
        output.extend(decoder.decompress(block, size + 1 - len(output)))
        if len(output) > size:
            raise ValueError("expanded data exceeds declared size")
    if len(output) != size or decoder.unused_data or stream.read(1):
        raise ValueError("size mismatch or trailing compressed data")
    return bytes(output)


class _Reader:
    """A cursor bounded by a record, property value, or the entire payload."""

    def __init__(self, data, warnings, names=None, offset=0):
        self.data = data
        self.pos = 0
        self.offset = offset
        self.warnings = warnings
        self.names = names  # None selects ordinary GVAS inline names

    def warn(self, pos, message):
        self.warnings.append("offset {}: {}".format(self.offset + pos, message))

    def take(self, size):
        start = self.pos
        if size < 0 or start + size > len(self.data):
            raise ValueError("invalid field length")
        self.pos += size
        return self.data[start:self.pos]

    def sub(self, size):
        offset = self.offset + self.pos
        return _Reader(self.take(size), self.warnings, self.names, offset)

    def unpack(self, fmt):
        layout = "<" + fmt
        size = struct.calcsize(layout)
        if self.pos + size > len(self.data):
            raise ValueError("truncated field")
        values = struct.unpack_from(layout, self.data, self.pos)
        self.pos += size
        return values

    def integer(self):
        return self.unpack("i")[0]

    def count(self, minimum=1):
        n = self.integer()
        if not 0 <= n <= min(2000000, (len(self.data) - self.pos) // minimum):
            raise ValueError("invalid collection length")
        return n

    def string(self):
        n = self.integer()
        if not n:
            return ""
        raw = self.take(n if n > 0 else -2 * n)
        text = raw.decode("utf-8" if n > 0 else "utf-16-le")
        if not text.endswith("\0"):
            raise ValueError("unterminated string")
        return text[:-1]

    def name(self):
        if self.names is None:
            return self.string()
        idx = self.integer()
        if not 0 <= idx < len(self.names):
            raise ValueError("invalid name index")
        return self.names[idx]

    def flag(self):
        n = self.unpack("B")[0]
        if n > 1:
            raise ValueError("invalid flag")
        return bool(n)

    def tag(self, name):
        kind = self.name()
        size, index = self.unpack("Ii")
        tag = dict(name=name, type=kind, size=size, index=index)
        if kind == "StructProperty":
            tag["struct"] = self.name()
            tag["struct_guid"] = self.take(16)
        elif kind in ("ByteProperty", "EnumProperty"):
            tag["enum"] = self.name()
        elif kind == "BoolProperty":
            tag["value"] = self.flag()
        elif kind in ("ArrayProperty", "SetProperty", "MapProperty"):
            tag["inner"] = self.name()
            if kind == "MapProperty":
                tag["value_type"] = self.name()
        if self.flag():
            tag["guid"] = self.take(16)
        return tag

    def properties(self, depth=0, partial=False):
        if depth > 48:
            raise ValueError("nesting limit")
        tags = []
        while True:
            start = self.pos
            try:
                name = self.name()
                if name in ("None", ""):
                    return tags
                tag = self.tag(name)
                body = self.sub(tag["size"])
            except ValueError:
                if not partial:
                    raise
                self.warn(start, "unreadable property list, retained remainder")
                self.pos = start
                return tags
            try:
                tag["value"] = body.value(tag, depth)
                if body.pos != len(body.data):
                    raise ValueError("incomplete value")
            except ValueError:
                body.warn(0, "retained undecoded property value")
                tag["value"] = body.data
            tags.append(tag)

    def structure(self, kind, depth):
        if kind in _STRUCTS:
            values = self.unpack(_STRUCTS[kind])
            return values[0] if len(values) == 1 else values
        if kind == "GameplayTagContainer":
            return [self.name() for _ in range(self.count(4))]
        return self.properties(depth + 1)

    def text(self):
        flags, history = self.unpack("Ib")
        result = dict(flags=flags, history=history)
        if history == -1:
            result["source"] = self.string() if self.integer() else None
        elif history == 0:
            result.update(namespace=self.string(), key=self.string(), source=self.string())
        elif history == 11:
            result.update(table=self.string(), key=self.string())
        else:
            raise ValueError("unsupported text history")
        return result

    def scalar(self, kind, depth, width=None):
        if kind in _NUMBERS:
            return self.unpack(_NUMBERS[kind])[0]
        if kind == "BoolProperty":
            return self.flag()
        if kind == "StrProperty":
            return self.string()
        if kind == "NameProperty":
            return self.name()
        if kind in ("ByteProperty", "EnumProperty"):
            if width == 1 or (kind == "ByteProperty" and width is None):
                return self.unpack("B")[0]
            return self.name()
        if kind == "ObjectProperty":
            if self.names is None:
                return self.string()
            ref = self.integer()
            if ref == -3:
                return self.name()
            return ref
        if kind == "TextProperty":
            return self.text()
        if kind == "StructProperty":
            return self.properties(depth + 1)
        raise ValueError("unsupported type")

    def value(self, tag, depth):
        kind = tag["type"]
        if kind == "BoolProperty":
            return tag["value"]
        if kind == "StructProperty":
            return self.structure(tag["struct"], depth)
        if kind == "ArrayProperty":
            n = self.count()
            inner = tag["inner"]
            if inner == "StructProperty":
                desc = self.tag(self.name())
                if desc["type"] != inner:
                    raise ValueError("missing struct array descriptor")
                tag["element"] = desc
                return [self.structure(desc["struct"], depth) for _ in range(n)]
            width = (len(self.data) - self.pos) // n if n else None
            return [self.scalar(inner, depth, width) for _ in range(n)]
        if kind in ("MapProperty", "SetProperty"):
            key = tag["inner"]
            tag["removed"] = [self.scalar(key, depth) for _ in range(self.count())]
            n = self.count()
            if kind == "SetProperty":
                return [self.scalar(key, depth) for _ in range(n)]
            return [(self.scalar(key, depth), self.scalar(tag["value_type"], depth))
                    for _ in range(n)]
        return self.scalar(kind, depth, tag["size"])

    def containers(self, index, entities):
        """Read the slot table and bound component records by their datum refs."""
        header = self.unpack("ii")
        slots = [self.unpack("ii") for _ in range(self.count(8))]
        reserved = self.integer()
        records = []
        for _ in range(self.count(16)):
            ref = self.unpack("iii")
            if ref[2] != index:
                raise ValueError("invalid container reference")
            props = self.properties()
            record = dict(ref=ref, properties=props, owner=self.unpack("iii"))
            if entities:
                record["components"] = [self.unpack("iii") for _ in range(self.count(12))]
                record["parent"] = self.unpack("iii")
                record["children"] = [self.unpack("iii") for _ in range(self.count(12))]
            records.append(record)
        if self.pos != len(self.data):
            raise ValueError("unexpected container tail")
        return dict(header=header, slots=slots, reserved=reserved, records=records)

    def object_record(self, index):
        path = self.string()
        obj = dict(path=path, type=path.rsplit(".", 1)[-1], name=self.name())
        flags, save_flags, outer = self.unpack("IBi")
        obj.update(flags=flags, save_flags=save_flags, outer=outer)
        custom = self.integer() if save_flags & 4 else None
        size = self.integer()
        body = self.sub(size)
        if not size:
            return obj
        # The container header starts with a negative serial, unlike a tag.
        if (obj["type"].endswith("Container") and size >= 4
                and struct.unpack_from("<i", body.data)[0] < 0):
            try:
                obj["container"] = body.containers(index, obj["type"] == "AstroEntityContainer")
            except ValueError:
                body.warn(0, "retained undecoded entity container")
                obj["raw"] = body.data
            return obj
        if custom is not None:
            if not 0 <= custom <= size:
                body.warn(0, "invalid custom offset")
                obj["raw"] = body.data
                return obj
            obj["custom"] = body.data[custom:]
            body.data = body.data[:custom]
        if body.data:
            obj["properties"] = body.properties(partial=True)
            tail = body.data[body.pos:]
            if tail:
                obj["tail"] = tail
                if len(tail) != 4 and obj["type"] not in (
                        "VoxelVolumeComponent", "ResourceExtractorManager", "PlayControllerInstance_C"):
                    body.warn(body.pos, "unexpected object tail")
        return obj

    def chunk(self, chunk):
        chunk["version"] = self.integer()
        self.names = chunk["names"] = [self.string() for _ in range(self.count(4))]
        objects = chunk["objects"] = []
        actors = chunk["actors"] = []
        for index in range(self.count(21)):
            start = self.pos
            try:
                objects.append(self.object_record(index))
            except ValueError:
                self.pos = start
                raise
        chunk["actor_count"] = self.count(52)
        for _ in range(chunk["actor_count"]):
            index = self.integer()
            if not 0 <= index < len(objects):
                raise ValueError("bad actor reference")
            actor = dict(object=index)
            for field in ("children", "components"):
                actor[field] = [(self.name(), self.integer()) for _ in range(self.count(8))]
            actor["rotation"] = self.unpack("4f")
            actor["position"] = self.unpack("3f")
            actor["scale"] = self.unpack("3f")
            actors.append(actor)
        chunk["roots"] = [self.integer() for _ in range(self.count(4))]
        chunk["first_import"] = self.integer()

    def world(self, save):
        save["format_version"], save["level_flag"] = self.unpack("IB")
        save["level"] = self.string()
        save["level_index"] = self.integer()
        save["world"] = {}
        self.chunk(save["world"])
        if self.integer() != 0:
            self.pos -= 4
            raise ValueError("unsupported controller section")
        players = save["players"] = []
        for _ in range(self.count(28)):
            player = {}
            players.append(player)
            self.chunk(player)
            player["trailer"] = self.take(8)


def parse_gvas(data):
    """Parse an uncompressed UE4 GVAS. Retain unknown sections in memory."""
    if not data.startswith(b"GVAS"):
        raise ValueError("missing GVAS signature")
    save = dict(warnings=[], payload_size=len(data))
    r = _Reader(data, save["warnings"])
    r.pos = 4
    try:
        save["save_version"], save["package_version"] = r.unpack("II")
        if save["save_version"] not in (1, 2):
            raise ValueError("unsupported GVAS version")
        save["engine"] = r.unpack("3H")
        save["changelist"] = r.integer()
        save["branch"] = r.string()
        if save["save_version"] == 2:
            save["custom_format"] = r.integer()
            save["custom_versions"] = [r.unpack("16si") for _ in range(r.count(20))]
        save["class"] = r.string()
        save["properties"] = r.properties(partial=True)
        if data[r.pos:r.pos + 4] == bytes(4):
            r.pos += 4
        if save["class"] == "AstroSave" and r.pos < len(data):
            r.world(save)
        if r.pos != len(data):
            r.warn(r.pos, "unparsed trailing data")
            save["tail"] = data[r.pos:]
    except ValueError:
        r.warn(r.pos, "incomplete or unsupported section")
        save["raw"] = data
    return save


def load_save(path):
    """Load one wrapped zlib stream. Malformed envelopes raise ValueError."""
    with open(path, "rb") as stream:
        header = stream.read(16)
        if len(header) != 16 or header[:4] != SIGNATURE[:4]:
            raise ValueError("invalid Astroneer header")
        magic, version, size = struct.unpack("<8sII", header)
        try:
            payload = _inflate(stream, size)
        except zlib.error as exc:
            raise ValueError("invalid zlib stream") from exc
    save = parse_gvas(payload)
    save["container_version"] = version
    if magic != SIGNATURE or version != 1:
        save["warnings"].append("unrecognized header variant")
    return save


def _values(tags):
    # Raw fallback bytes must never count as a truthy flag or a collection.
    if not isinstance(tags, list):
        return {}
    return {t["name"]: t["value"] for t in tags if isinstance(t, dict)
            and "name" in t and "value" in t and not isinstance(t["value"], bytes)}


def _props(record):
    return _values(record.get("properties", ()))


def _records(obj):
    return obj.get("container", {}).get("records", ())


def _research(objects, entities):
    """Follow the research record's owner back to the world game state."""
    world_refs = {}
    for entity in entities:
        actor = _props(entity).get("ViewActor")
        if (isinstance(actor, int) and 0 <= actor < len(objects)
                and objects[actor]["type"] == "Astro_Gates_GameState_Instance_C"):
            world_refs[entity["ref"]] = entity["components"]
    for obj in objects:
        if obj["type"] != "ResearchProgressionComponentContainer":
            continue
        for record in _records(obj):
            if record["ref"] not in world_refs.get(record["owner"], ()):
                continue
            props = _props(record)
            result = {}
            points = props.get("CurrentPointBalance")
            if isinstance(points, (int, float)) and math.isfinite(points):
                result["balance"] = points
            total = _values(props.get("TotalResearch"))
            for name in ("Points", "Time"):
                value = total.get(name)
                if isinstance(value, (int, float)) and math.isfinite(value):
                    result[name.lower()] = value
            for name in ("UnlockedItemTypes", "KnownItemTypes"):
                if isinstance(props.get(name), list):
                    result[name] = len(props[name])
            return result
    return {}


def _gate_states(props, planet_names):
    result = {}
    rows = _values(props.get("ReplicationData")).get("PlanetaryGateObjectsStates")
    if isinstance(rows, list):
        for row in rows:
            values = _values(row)
            ref = values.get("Planet")
            if isinstance(ref, int) and ref in planet_names:
                result[planet_names[ref]] = {
                    k: v for k, v in values.items() if type(v) in (int, bool)
                    and k in ("bEngineActivated", "NumChambersActivated")
                }
    return result


def _planet(position, centers):
    # Zero transforms include managers and unpositioned objects. Reject distant
    # objects in space. Natural pads in the sample are within 121k of a center.
    if not centers or not any(position) or not all(map(math.isfinite, position)):
        return None
    distance2, name = min(
        (sum((x - y) ** 2 for x, y in zip(position, center)), name)
        for name, center in centers.items()
    )
    return name if 0 < distance2 <= 160000 ** 2 else None


_BASE_TYPES = ("Shelter_", "LandingPad_Starter_", "Oxygenator_", "Platform_Standard_",
               "Smelter_", "ResearchModule_Tier", "Printer_Breadboards_", "Shredder_")


def _tethers(actors, objects, locations):
    posts = []
    attach = {}
    connections = {}
    for actor in actors:
        idx = actor["object"]
        if objects[idx]["type"] != "TetherPost_C":
            continue
        post = dict(object=idx, position=actor["position"], planet=locations[idx],
                    placed=None, attached=None, oxygen=_props(objects[idx]).get("REP Oxygen"))
        for _, ref in actor["components"]:
            if not 0 <= ref < len(objects) or objects[ref]["outer"] != idx:
                continue
            component = objects[ref]
            if component["type"] == "TetherPostComponent":
                post["placed"] = _props(component).get("Placed")
            elif component["type"] == "TerrainPhysicsComponent":
                post["attached"] = _props(component).get("bIsAttachedToTerrain")
            elif component["type"] == "TetherAttachComponent":
                attach[ref] = idx
                refs = _props(component).get("ConnectedTetherPosts")
                if isinstance(refs, list):
                    connections[ref] = refs
        posts.append(post)

    edges = {(attach[src], attach[dst]) for src, refs in connections.items()
             for dst in refs if isinstance(dst, int) and dst in attach and src != dst}
    links = sorted((x, y) for x, y in edges if x < y and (y, x) in edges)
    placed = [p for p in posts if p["placed"] is True]
    return dict(tethers=posts, tether_actor_count=len(posts), tether_count=len(placed),
                unplaced_count=sum(p["placed"] is False for p in posts),
                unknown_placement=len(posts) - sum(type(p["placed"]) is bool for p in posts),
                tethers_by_planet=dict(Counter(p["planet"] or "unknown" for p in placed)),
                tether_links=links, reciprocal_links=len(links),
                unmatched_references=sum(map(len, connections.values())) - 2 * len(links))


def summarize(save):
    """Return snapshot facts without player identifiers, names or raw data.

    tether_count counts confirmed placed posts. tethers includes all post
    actors, keyed for joins by their world object index. Positions are XYZ
    in the original packed map coordinate system. Planet names are internal.
    """
    result = {k: save[k] for k in ("container_version", "payload_size", "save_version",
                                   "engine", "package_version", "format_version") if k in save}
    result["warning_count"] = len(save["warnings"])
    world = save.get("world", {})
    if "actors" not in world:
        return result
    actors = world["actors"]
    objects = world["objects"]
    result["actor_table_complete"] = len(actors) == world.get("actor_count")
    centers = {}
    planet_names = {}
    for actor in actors:
        kind = objects[actor["object"]]["type"]
        if kind.startswith("T2_Planet_") and kind.endswith("_C"):
            if all(map(math.isfinite, actor["position"])):
                name = kind[len("T2_Planet_"):-2]
                centers[name] = actor["position"]
                planet_names[actor["object"]] = name
    locations = {}
    histogram = Counter()
    by_planet = {name: Counter() for name in centers}
    by_planet["unknown"] = Counter()
    modules = []
    for actor in actors:
        idx = actor["object"]
        obj = objects[idx]
        kind = obj["type"]
        position = actor["position"]
        planet = locations[idx] = _planet(position, centers)
        histogram[kind] += 1
        by_planet[planet or "unknown"][kind] += 1
        if kind.startswith(_BASE_TYPES):
            modules.append(dict(type=kind, position=position, planet=planet))
        if kind == "Astro_Gates_GameState_Instance_C":
            props = _props(obj)
            result["gates"] = _gate_states(props, planet_names)
            result["creative_flags"] = {k: v for k, v in props.items()
                                        if k.startswith("bCreative") and type(v) is bool}
            result["world_flags"] = {k: v for k, v in props.items() if type(v) is bool and
                                     k in ("bIsIndividualDedicatedServerGame", "bIsMultiplayerEnabled",
                                           "bAchievementProgressionDisabled", "StormsEnabled",
                                           "StormsMissionBlocked", "IsInExpansionEnvironment")}
        elif kind == "AstroMissionsManager":
            result["missions"] = {k: len(v) for k, v in _props(obj).items()
                                  if k in ("ActiveMissions", "CompletedMissions")
                                  and isinstance(v, list)}

    entities = [r for obj in objects if obj["type"] == "AstroEntityContainer"
                for r in _records(obj)]
    entity_types = {name: Counter() for name in by_planet}
    for entity in entities:
        ref = _props(entity).get("ViewActor")
        if isinstance(ref, int) and ref in locations:
            entity_types[locations[ref] or "unknown"][objects[ref]["type"]] += 1
        else:
            entity_types["unknown"]["unresolved"] += 1
    result.update(object_count=len(objects), actor_count=len(actors), entity_count=len(entities),
                  entity_types_by_planet={k: dict(v.most_common()) for k, v in entity_types.items()},
                  actor_types=dict(histogram.most_common()), planets=centers,
                  actor_types_by_planet={k: dict(v.most_common()) for k, v in by_planet.items()},
                  base_modules=modules, research=_research(objects, entities))
    if "players" in save:
        result["player_chunks"] = len(save["players"])
        result["player_avatars"] = sum(
            obj["type"] == "DesignAstro_C" for p in save["players"] for obj in p.get("objects", ())
        )
    result.update(_tethers(actors, objects, locations))
    return result


def _print_summary(info):
    engine = ".".join(map(str, info.get("engine", ()))) or "unknown"
    print("GVAS {}  UE {}  {:,} bytes  {} warnings".format(
        info.get("save_version", "?"), engine, info["payload_size"], info["warning_count"]))
    if "actor_count" not in info:
        print("No world actor table decoded")
        return
    if not info["actor_table_complete"]:
        print("Incomplete actor table. Counts below are partial.")
    print("World format {}  {:,} objects  {:,} actors  {:,} entities  {} player chunks".format(
        info["format_version"], info["object_count"], info["actor_count"],
        info["entity_count"], info.get("player_chunks", "?")))
    print("Tethers  {tether_count} placed / {tether_actor_count} actors  "
          "{unplaced_count} unplaced  {unknown_placement} unknown  "
          "{reciprocal_links} reciprocal links".format(**info))
    print("Placed posts by nearest planet  " + ", ".join(
        "{} {}".format(k, info["tethers_by_planet"].get(k, 0)) for k in info["actor_types_by_planet"]))
    print("Starter shelters {}  Research modules {}  World tether bundles {}".format(
        *(info["actor_types"].get(k, 0) for k in
          ("Shelter_T4_Starter_C", "ResearchModule_Tier2_C", "TetherBundle_C"))))
    research = info["research"]
    if "balance" in research:
        print("Research balance {:,.2f}  Unlocked item types {}".format(
            research["balance"], research.get("UnlockedItemTypes", "?")))
    missions = info.get("missions", {})
    print("Creative mode {}  Missions {} completed, {} active".format(
        info.get("creative_flags", {}).get("bCreativeModeActive", "?"),
        missions.get("CompletedMissions", "?"), missions.get("ActiveMissions", "?")))


def main():
    parser = argparse.ArgumentParser(description="Read-only Astroneer snapshot statistics")
    parser.add_argument("file", metavar="FILE")
    parser.add_argument("--summary", action="store_true", help="show snapshot totals (default)")
    parser.add_argument("--dump-types", action="store_true", help="list world actor class counts")
    args = parser.parse_args()
    try:
        info = summarize(load_save(args.file))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.summary or not args.dump_types:
        _print_summary(info)
    if args.dump_types:
        for kind, count in info.get("actor_types", {}).items():
            print("{:6}  {}".format(count, kind))


if __name__ == "__main__":
    main()
