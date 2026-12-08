"""Validated dataclasses for `anymachine.sdc/v1` asset manifests and stage receipts."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

SCHEMA_VERSION = "anymachine.sdc/v1"
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
VALID_JOINT_TYPES = ("hinge", "slider", "ball", "fixed")
VALID_SPLICE_MODES = ("flat", "skeleton")
VALID_ASSET_KINDS = ("static", "articulated")

Vec3 = tuple[float, float, float]


def _check_ident(value: str, label: str) -> str:
    if not isinstance(value, str) or not IDENT_RE.fullmatch(value):
        raise ValueError(
            f"{label} must match [A-Za-z_][A-Za-z0-9_]* (no hyphens — Godot suffixes are added post-export), got {value!r}"
        )
    return value


def _vec3(raw: Any, label: str) -> Vec3:
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise ValueError(f"{label} must be a 3-element numeric vector, got {raw!r}")
    out = (float(raw[0]), float(raw[1]), float(raw[2]))
    if any(not math.isfinite(c) for c in out):
        raise ValueError(f"{label} contains non-finite component: {out!r}")
    return out


@dataclass(frozen=True)
class LinkSpec:
    name: str
    parent: str | None = None
    anchor_zup: Vec3 = (0.0, 0.0, 0.0)


@dataclass(frozen=True)
class JointSpec:
    name: str
    parent: str
    child: str
    type: Literal["hinge", "slider", "ball", "fixed"]
    anchor_zup: Vec3
    axis_zup: Vec3
    range: tuple[float, float]
    rest: float = 0.0


@dataclass(frozen=True)
class PistonSpec:
    name: str
    base: str
    target: str
    base_anchor_zup: Vec3
    target_anchor_zup: Vec3
    stroke: tuple[float, float]
    cylinder_link: str | None = None
    rod_link: str | None = None


@dataclass(frozen=True)
class ParamSpec:
    name: str
    clip: str
    joint: str
    from_val: float
    to_val: float
    duration: float = 1.0
    fps: int = 24
    interpolation: str = "LINEAR"
    default: float = 0.0
    extra_bones: tuple[str, ...] = ()
    requires: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class CycleActuation:
    joint: str
    from_val: float
    to_val: float
    ease: str = "smoothstep"
    cyclic: bool = True
    continuous: bool = False


@dataclass(frozen=True)
class CycleSpec:
    name: str
    duration: float = 2.0
    fps: int = 24
    loop: bool = True
    actuations: tuple[CycleActuation, ...] = ()


@dataclass(frozen=True)
class ConditioningSpec:
    bake_res: int = 512
    ao_mode: Literal["sdf", "raytrace"] = "sdf"
    explode_ao: bool = True
    explode_gap_factor: float = 1.6
    explode_step_m: float | None = None
    max_hulls: int = 6
    lod_ratios: tuple[float, ...] = ()
    collision_layer: int = 1
    collision_mask: int = 1
    density_kg_m3: float = 2700.0


@dataclass(frozen=True)
class AssetManifest:
    asset: str
    kind: Literal["static", "articulated"]
    root_link: str
    splice_mode: Literal["flat", "skeleton"] = "skeleton"
    links: tuple[LinkSpec, ...] = ()
    joints: dict[str, JointSpec] = field(default_factory=dict)
    pistons: tuple[PistonSpec, ...] = ()
    params: dict[str, ParamSpec] = field(default_factory=dict)
    cycles: dict[str, CycleSpec] = field(default_factory=dict)
    conditioning: ConditioningSpec = field(default_factory=ConditioningSpec)
    contact_exclude: tuple[tuple[str, str], ...] = ()
    schema: str = SCHEMA_VERSION
    units: str = "meters"
    forward_zup: str = "+Y"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AssetManifest:
        schema = str(data.get("schema", ""))
        if schema != SCHEMA_VERSION:
            raise ValueError(f"Unsupported manifest schema {schema!r}; expected {SCHEMA_VERSION!r}")

        asset = _check_ident(str(data["asset"]), "asset")
        kind = str(data.get("kind", "articulated"))
        if kind not in VALID_ASSET_KINDS:
            raise ValueError(f"kind must be one of {VALID_ASSET_KINDS}, got {kind!r}")

        default_mode = "flat" if kind == "static" else "skeleton"
        splice_mode = str(data.get("splice_mode", default_mode))
        if splice_mode not in VALID_SPLICE_MODES:
            raise ValueError(f"splice_mode must be one of {VALID_SPLICE_MODES}, got {splice_mode!r}")

        root_link = _check_ident(str(data["root_link"]), "root_link")

        raw_links = data.get("links", [])
        if not raw_links:
            raw_links = [{"name": root_link, "parent": None, "anchor_zup": [0.0, 0.0, 0.0]}]
        links = tuple(
            LinkSpec(
                name=_check_ident(str(item["name"]), "links[].name"),
                parent=_check_ident(str(item["parent"]), "links[].parent")
                if item.get("parent") is not None
                else None,
                anchor_zup=_vec3(item.get("anchor_zup", [0.0, 0.0, 0.0]), f"links[{item['name']}].anchor_zup"),
            )
            for item in raw_links
        )

        joints: dict[str, JointSpec] = {}
        for jname, jdata in data.get("joints", {}).items():
            _check_ident(jname, "joints key")
            jtype = str(jdata["type"])
            if jtype not in VALID_JOINT_TYPES:
                raise ValueError(f"joints[{jname}].type must be in {VALID_JOINT_TYPES}, got {jtype!r}")
            jrange = jdata.get("range", [0.0, 0.0])
            if len(jrange) != 2 or float(jrange[0]) > float(jrange[1]):
                raise ValueError(f"joints[{jname}].range must be [lo, hi] with lo <= hi, got {jrange!r}")
            axis = _vec3(jdata.get("axis_zup", [0.0, 0.0, 1.0]), f"joints[{jname}].axis_zup")
            alen = math.sqrt(axis[0] ** 2 + axis[1] ** 2 + axis[2] ** 2)
            if jtype in ("hinge", "slider") and alen < 1e-8:
                raise ValueError(f"joints[{jname}].axis_zup must be non-zero")
            axis_n = (axis[0] / alen, axis[1] / alen, axis[2] / alen) if alen >= 1e-8 else (0.0, 0.0, 1.0)
            joints[jname] = JointSpec(
                name=jname,
                parent=_check_ident(str(jdata["parent"]), f"joints[{jname}].parent"),
                child=_check_ident(str(jdata["child"]), f"joints[{jname}].child"),
                type=jtype,  # type: ignore[arg-type]
                anchor_zup=_vec3(jdata["anchor_zup"], f"joints[{jname}].anchor_zup"),
                axis_zup=axis_n,
                range=(float(jrange[0]), float(jrange[1])),
                rest=float(jdata.get("rest", 0.0)),
            )

        pistons = tuple(
            PistonSpec(
                name=_check_ident(str(p["name"]), "pistons[].name"),
                base=_check_ident(str(p["base"]), f"pistons[{p['name']}].base"),
                target=_check_ident(str(p["target"]), f"pistons[{p['name']}].target"),
                base_anchor_zup=_vec3(p["base_anchor_zup"], f"pistons[{p['name']}].base_anchor_zup"),
                target_anchor_zup=_vec3(p["target_anchor_zup"], f"pistons[{p['name']}].target_anchor_zup"),
                stroke=(float(p["stroke"][0]), float(p["stroke"][1])),
                cylinder_link=_check_ident(str(p["cylinder_link"]), "cylinder_link")
                if p.get("cylinder_link")
                else None,
                rod_link=_check_ident(str(p["rod_link"]), "rod_link") if p.get("rod_link") else None,
            )
            for p in data.get("pistons", [])
        )

        params: dict[str, ParamSpec] = {}
        for pname, pdata in data.get("params", {}).items():
            _check_ident(pname, "params key")
            clip = _check_ident(str(pdata.get("clip", f"{pname}_param")), f"params[{pname}].clip")
            interp = str(pdata.get("interpolation", "LINEAR"))
            if interp != "LINEAR":
                raise ValueError(f"params[{pname}].interpolation must be 'LINEAR', got {interp!r}")
            dur = float(pdata.get("duration", 1.0))
            fps = int(pdata.get("fps", 24))
            default = float(pdata.get("default", 0.0))
            if dur <= 0 or fps <= 0:
                raise ValueError(f"params[{pname}] requires duration > 0 and fps > 0")
            if not (0.0 <= default <= 1.0):
                raise ValueError(f"params[{pname}].default must be in [0, 1], got {default}")
            reqs = {str(k): float(v) for k, v in pdata.get("requires", {}).items()}
            raw_extra = pdata.get("extra_bones", pdata.get("bones", ()))
            extra_bones = tuple(
                _check_ident(str(b), f"params[{pname}].bones[]") for b in raw_extra
            )
            params[pname] = ParamSpec(
                name=pname,
                clip=clip,
                joint=_check_ident(str(pdata["joint"]), f"params[{pname}].joint"),
                from_val=float(pdata["from"]),
                to_val=float(pdata["to"]),
                duration=dur,
                fps=fps,
                interpolation=interp,
                default=default,
                extra_bones=extra_bones,
                requires=reqs,
            )

        cycles: dict[str, CycleSpec] = {}
        for cname, cdata in data.get("cycles", {}).items():
            _check_ident(cname, "cycles key")
            acts = tuple(
                CycleActuation(
                    joint=_check_ident(str(a["joint"]), f"cycles[{cname}].joint"),
                    from_val=float(a["from"]),
                    to_val=float(a["to"]),
                    ease=str(a.get("ease", "smoothstep")),
                    cyclic=bool(a.get("cyclic", True)),
                    continuous=bool(a.get("continuous", False)),
                )
                for a in cdata.get("actuations", [])
            )
            cycles[cname] = CycleSpec(
                name=cname,
                duration=float(cdata.get("duration", 2.0)),
                fps=int(cdata.get("fps", 24)),
                loop=bool(cdata.get("loop", True)),
                actuations=acts,
            )

        cond_raw = data.get("conditioning", {})
        cond = ConditioningSpec(
            bake_res=int(cond_raw.get("bake_res", 512)),
            ao_mode=str(cond_raw.get("ao_mode", "sdf")),  # type: ignore[arg-type]
            explode_ao=bool(cond_raw.get("explode_ao", kind == "articulated")),
            explode_gap_factor=float(cond_raw.get("explode_gap_factor", 1.6)),
            explode_step_m=float(cond_raw["explode_step_m"])
            if cond_raw.get("explode_step_m") is not None
            else None,
            max_hulls=int(cond_raw.get("max_hulls", 6)),
            lod_ratios=tuple(float(x) for x in cond_raw.get("lod_ratios", ())),
            collision_layer=int(cond_raw.get("collision_layer", 1)),
            collision_mask=int(cond_raw.get("collision_mask", 1)),
            density_kg_m3=float(cond_raw.get("density_kg_m3", 2700.0)),
        )

        excludes = tuple(
            (_check_ident(str(pair[0]), "contact_exclude[0]"), _check_ident(str(pair[1]), "contact_exclude[1]"))
            for pair in data.get("contact_exclude", [])
        )

        obj = cls(
            asset=asset,
            kind=kind,  # type: ignore[arg-type]
            root_link=root_link,
            splice_mode=splice_mode,  # type: ignore[arg-type]
            links=links,
            joints=joints,
            pistons=pistons,
            params=params,
            cycles=cycles,
            conditioning=cond,
            contact_exclude=excludes,
            schema=schema,
            units=str(data.get("units", "meters")),
            forward_zup=str(data.get("forward_zup", "+Y")),
        )
        obj.validate()
        return obj

    @classmethod
    def load(cls, path: Path) -> AssetManifest:
        return cls.from_dict(json.loads(path.read_text("utf-8")))

    def link_map(self) -> dict[str, LinkSpec]:
        return {lk.name: lk for lk in self.links}

    def topological_links(self) -> list[LinkSpec]:
        by_name = self.link_map()
        visited: dict[str, int] = {}
        ordered: list[LinkSpec] = []

        def dfs(name: str) -> None:
            state = visited.get(name, 0)
            if state == 1:
                raise ValueError(f"Cycle detected in links hierarchy involving {name!r}")
            if state == 2:
                return
            visited[name] = 1
            lk = by_name[name]
            if lk.parent is not None:
                dfs(lk.parent)
            visited[name] = 2
            ordered.append(lk)

        for lk in self.links:
            dfs(lk.name)
        return ordered

    def validate(self) -> None:
        names = [lk.name for lk in self.links]
        if len(set(names)) != len(names):
            raise ValueError(f"Duplicate link names in manifest: {names}")
        by_name = self.link_map()
        if self.root_link not in by_name:
            raise ValueError(f"root_link {self.root_link!r} is not listed in links")
        if by_name[self.root_link].parent is not None:
            raise ValueError(f"root_link {self.root_link!r} must have parent=null")
        for lk in self.links:
            if lk.name != self.root_link and lk.parent is None:
                raise ValueError(f"Non-root link {lk.name!r} must specify a parent")
            if lk.parent is not None and lk.parent not in by_name:
                raise ValueError(f"Link {lk.name!r} references unknown parent {lk.parent!r}")
        self.topological_links()

        for j in self.joints.values():
            if j.parent not in by_name or j.child not in by_name:
                raise ValueError(f"Joint {j.name!r} references unknown link ({j.parent} -> {j.child})")
        for p in self.pistons:
            if p.base not in by_name or p.target not in by_name:
                raise ValueError(f"Piston {p.name!r} references unknown base/target")
            if p.stroke[0] > p.stroke[1]:
                raise ValueError(f"Piston {p.name!r} has invalid stroke {p.stroke}")
        for pm in self.params.values():
            if pm.joint not in self.joints:
                raise ValueError(f"Param {pm.name!r} references unknown joint {pm.joint!r}")
            for eb in pm.extra_bones:
                if eb not in by_name:
                    raise ValueError(f"Param {pm.name!r} references unknown bone {eb!r}")
            for req in pm.requires:
                if req not in self.params:
                    raise ValueError(f"Param {pm.name!r} requires unknown param {req!r}")
        for cy in self.cycles.values():
            for act in cy.actuations:
                if act.joint not in self.joints:
                    raise ValueError(f"Cycle {cy.name!r} references unknown joint {act.joint!r}")
        if self.conditioning.ao_mode not in ("sdf", "raytrace"):
            raise ValueError(f"Invalid ao_mode {self.conditioning.ao_mode!r}")
        if not (1 <= self.conditioning.max_hulls <= 64):
            raise ValueError(f"max_hulls must be in 1..64, got {self.conditioning.max_hulls}")
        if self.conditioning.bake_res < 32:
            raise ValueError(f"bake_res must be >= 32, got {self.conditioning.bake_res}")

    def is_descendant_of(self, node: str, ancestor: str) -> bool:
        """Return True if `node` equals `ancestor` or descends from it."""
        by_name = self.link_map()
        cur: str | None = node
        while cur is not None:
            if cur == ancestor:
                return True
            cur = by_name[cur].parent
        return False

    def param_bones(self, param_name: str) -> list[str]:
        """Return ordered unique bones driven by `param_name` (incl. spanning pistons)."""
        pm = self.params[param_name]
        driven_child = self.joints[pm.joint].child
        ordered: list[str] = [driven_child]
        seen: set[str] = {driven_child}

        def add(b: str | None) -> None:
            if b and b not in seen:
                seen.add(b)
                ordered.append(b)

        for eb in pm.extra_bones:
            add(eb)
        # Auto-include auxiliary hydraulic piston links spanning across this joint!
        for pist in self.pistons:
            base_in = self.is_descendant_of(pist.base, driven_child)
            tgt_in = self.is_descendant_of(pist.target, driven_child)
            if base_in != tgt_in:
                add(pist.cylinder_link)
                add(pist.rod_link)
        return ordered

    def to_godot_extras(self, *, ao_mode_result: str = "exploded", tier: str = "fast") -> dict[str, Any]:
        return {
            "schema": self.schema,
            "asset": self.asset,
            "kind": self.kind,
            "splice_mode": self.splice_mode,
            "units": self.units,
            "up_axis": "+Y",
            "forward_axis": "-Z",
            "root_link": self.root_link,
            "bake_tier": tier,
            "ao_mode": ao_mode_result,
            "collision_layer": self.conditioning.collision_layer,
            "collision_mask": self.conditioning.collision_mask,
            "bones": [
                {
                    "name": lk.name,
                    "parent": lk.parent,
                    "anchor_yup": [lk.anchor_zup[0], lk.anchor_zup[2], -lk.anchor_zup[1]],
                }
                for lk in self.topological_links()
            ],
            "params": {
                pm.name: {
                    "clip": pm.clip,
                    "joint": pm.joint,
                    "bone": self.joints[pm.joint].child,
                    "bones": self.param_bones(pm.name),
                    "joint_type": self.joints[pm.joint].type,
                    "from": pm.from_val,
                    "to": pm.to_val,
                    "duration": pm.duration,
                    "fps": pm.fps,
                    "interpolation": pm.interpolation,
                    "default": pm.default,
                    "requires": pm.requires,
                }
                for pm in self.params.values()
            },
            "cycles": sorted(self.cycles.keys()),
        }
