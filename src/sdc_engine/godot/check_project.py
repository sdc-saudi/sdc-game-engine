"""Deterministic static Godot 4.3–4.8 RC2 project validator (zero engine startup).

Checks:
  1. `project.godot` fingerprinting (`config/features`, minor version, renderer,
     Web renderer override, Jolt 3D physics engine, stretch defaults, autoloads).
  2. `.tscn` / `.tres` graph integrity (`format=3`, legacy `load_steps=` on 4.6+,
     duplicate node `unique_id=`, dangling `ExtResource`/`SubResource` IDs,
     invalid `[node parent="..."]` paths, missing `res://` files).
  3. `.uid` sidecar graph & `uid://` cross-reference validity (Godot 4.4+).
  4. GDScript static checks including **Godot 4.8 RC2 forward gates**:
     - Disallowed standalone string-literal comments (use `#` / `##`).
     - Disallowed scripts inheriting their own inner class (`class Inner extends Outer`).
     - Legacy Godot 3 keyword traps (`yield(`, `onready var`, `export var`).
     - Missing literal `res://` paths in `load()` / `preload()`.
  5. Gated C# support (`.csproj` TFM check: `.NET 8/9` on 4.7.x, **`.NET 10.0+` on 4.8+**).
  6. `export_presets.cfg` checks: WebGL2 C# hard block, `thread_support=false` advisory,
     and credentials leak guard.
"""

from __future__ import annotations

import argparse
import configparser
import contextlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".godot",
    ".git",
    ".agents",
    ".claude",
    "__pycache__",
    ".venv",
    "node_modules",
    "artifacts",
    "exports",
    "build",
    "skills",
}

RES_PATH_RE = re.compile(r'res://[^\s"\'\]\)]+')
UID_TOKEN_RE = re.compile(r"uid://[A-Za-z0-9_]+")
HEADER_KV_RE = re.compile(r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|[^\s\]]+)')
EXT_REF_RE = re.compile(r'ExtResource\(\s*"([^"]+)"\s*\)')
SUB_REF_RE = re.compile(r'SubResource\(\s*"([^"]+)"\s*\)')
LOAD_RES_RE = re.compile(r'\b(?:pre)?load\(\s*["\'](res://[^"\']+)["\']\s*\)')
CLASS_NAME_RE = re.compile(r"^\s*class_name\s+([A-Za-z_][A-Za-z0-9_]*)\b")
INNER_CLASS_RE = re.compile(
    r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)\s+extends\s+([A-Za-z_][A-Za-z0-9_.]*)"
)
EXTENDS_TOP_RE = re.compile(r"^\s*extends\s+([A-Za-z_][A-Za-z0-9_.]*)")
TFM_RE = re.compile(r"<TargetFramework(?:s)?>([^<]+)</TargetFramework(?:s)?>")
FEATURES_RE = re.compile(r'config/features\s*=\s*PackedStringArray\(([^)]*)\)')
VER_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")
GODOT3_TRAPS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\byield\s*\("), "Godot 3 `yield()` found; use `await` in Godot 4"),
    (re.compile(r"^\s*onready\s+var\b"), "Godot 3 `onready var` found; use `@onready var`"),
    (re.compile(r"^\s*export(?:\s*\([^)]*\))?\s+var\b"), "Godot 3 `export var` found; use `@export var`"),
    (re.compile(r"\bKinematicBody(?:2D|3D)?\b"), "Godot 3 `KinematicBody*` found; use `CharacterBody*`"),
    (re.compile(r"\bextends\s+Spatial\b"), "Godot 3 `Spatial` found; use `Node3D`"),
)
STANDALONE_SINGLE_STR_RE = re.compile(r"""^\s*(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*(?:#.*)?$""")
TRIPLE_DELIM_RE = re.compile(r'("""|\'\'\')')
PROP_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_/]*)\s*=\s*(.+)$")
PROCEDURAL_ENV_RE = re.compile(
    r"\b(?:WorldEnvironment|DirectionalLight3D|OmniLight3D|SpotLight3D)\b"
)
UI_CLIP_CONTROL_TYPES = frozenset(
    {
        "Label",
        "RichTextLabel",
        "Button",
        "PanelContainer",
        "MarginContainer",
        "VBoxContainer",
        "HBoxContainer",
        "ProgressBar",
    }
)
UI_CONTAINER_TYPES = frozenset(
    {
        "Container",
        "AspectRatioContainer",
        "BoxContainer",
        "CenterContainer",
        "FlowContainer",
        "GridContainer",
        "HBoxContainer",
        "HFlowContainer",
        "HSplitContainer",
        "MarginContainer",
        "PanelContainer",
        "ScrollContainer",
        "SplitContainer",
        "SubViewportContainer",
        "TabContainer",
        "VBoxContainer",
        "VFlowContainer",
        "VSplitContainer",
    }
)
UI_CLIP_SKIP_ANCESTORS = frozenset({"ScrollContainer", "SubViewport"})
NODE3D_ROOT_TYPES = frozenset(
    {
        "Node3D",
        "StaticBody3D",
        "CharacterBody3D",
        "RigidBody3D",
        "AnimatableBody3D",
        "Area3D",
        "MeshInstance3D",
        "Camera3D",
    }
)
LIGHT3D_TYPES = frozenset({"DirectionalLight3D", "OmniLight3D", "SpotLight3D"})


def _parse_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw.strip())
    except ValueError:
        return None


@dataclass
class Issue:
    severity: str  # "error" | "warning" | "info"
    code: str
    file: str
    line: int | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "file": self.file,
            "line": self.line,
            "message": self.message,
        }


@dataclass
class ProjectFingerprint:
    config_version: int | None = None
    name: str = ""
    features: list[str] = field(default_factory=list)
    godot_minor: tuple[int, int] = (4, 7)
    renderer: str = "unknown"
    web_renderer: str | None = None
    physics_3d: str = "default"
    main_scene: str | None = None
    viewport_width: int = 1152
    viewport_height: int = 648
    stretch_mode: str | None = None
    stretch_aspect: str | None = None
    autoloads: dict[str, str] = field(default_factory=dict)
    has_csharp: bool = False
    csharp_tfms: list[str] = field(default_factory=list)
    export_presets: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_version": self.config_version,
            "name": self.name,
            "features": self.features,
            "godot_minor": list(self.godot_minor),
            "renderer": self.renderer,
            "web_renderer": self.web_renderer,
            "physics_3d": self.physics_3d,
            "main_scene": self.main_scene,
            "viewport_width": self.viewport_width,
            "viewport_height": self.viewport_height,
            "stretch_mode": self.stretch_mode,
            "stretch_aspect": self.stretch_aspect,
            "autoloads": self.autoloads,
            "has_csharp": self.has_csharp,
            "csharp_tfms": self.csharp_tfms,
            "export_presets": self.export_presets,
        }


def _iter_project_files(project_dir: Path, *, include_addons: bool = False) -> list[Path]:
    out: list[Path] = []
    for p in sorted(project_dir.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(project_dir).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if not include_addons and rel_parts and rel_parts[0] == "addons":
            continue
        out.append(p)
    return out


def _unquote(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s


def fingerprint_project(project_dir: Path) -> tuple[ProjectFingerprint, list[Issue]]:
    fp = ProjectFingerprint()
    issues: list[Issue] = []
    pg = project_dir / "project.godot"
    if not pg.is_file():
        issues.append(Issue("error", "MISSING_PROJECT_GODOT", "project.godot", None, "Missing project.godot"))
        return fp, issues

    text = pg.read_text("utf-8", errors="replace")
    section = ""
    for ln_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if "=" not in line:
            continue
        key, val = (part.strip() for part in line.split("=", 1))
        if section == "" and key == "config_version":
            try:
                fp.config_version = int(val)
            except ValueError:
                issues.append(Issue("error", "BAD_CONFIG_VERSION", "project.godot", ln_no, f"Invalid config_version={val!r}"))
        elif section == "application" and key == "config/name":
            fp.name = _unquote(val)
        elif section == "application" and key == "run/main_scene":
            fp.main_scene = _unquote(val)
        elif section == "application" and key == "config/features":
            m = FEATURES_RE.match(line)
            if m:
                fp.features = [
                    _unquote(tok.strip()) for tok in m.group(1).split(",") if tok.strip()
                ]
                for feat in fp.features:
                    vm = VER_RE.match(feat)
                    if vm:
                        fp.godot_minor = (int(vm.group(1)), int(vm.group(2)))
                    elif feat in ("Forward Plus", "Mobile", "GL Compatibility"):
                        fp.renderer = feat
        elif section == "rendering" and key == "renderer/rendering_method":
            fp.renderer = _unquote(val)
        elif section == "rendering" and key == "renderer/rendering_method.web":
            fp.web_renderer = _unquote(val)
        elif section == "physics" and key == "3d/physics_engine":
            fp.physics_3d = _unquote(val)
        elif section == "display" and key == "window/size/viewport_width":
            with contextlib.suppress(ValueError):
                fp.viewport_width = int(val)
        elif section == "display" and key == "window/size/viewport_height":
            with contextlib.suppress(ValueError):
                fp.viewport_height = int(val)
        elif section == "display" and key == "window/stretch/mode":
            fp.stretch_mode = _unquote(val)
        elif section == "display" and key == "window/stretch/aspect":
            fp.stretch_aspect = _unquote(val)
        elif section == "autoload":
            target = _unquote(val).lstrip("*")
            fp.autoloads[key] = target
            if target.startswith("res://"):
                disk = project_dir / target.removeprefix("res://")
                if not disk.is_file():
                    issues.append(
                        Issue("error", "BROKEN_AUTOLOAD", "project.godot", ln_no, f"Autoload {key!r} points to missing {target}")
                    )

    if fp.config_version != 5:
        issues.append(
            Issue(
                "error",
                "UNSUPPORTED_CONFIG_VERSION",
                "project.godot",
                None,
                f"Expected config_version=5 for Godot 4, got {fp.config_version!r}",
            )
        )
    if not fp.features:
        issues.append(
            Issue("warning", "MISSING_FEATURES", "project.godot", None, "Missing application/config/features version pin")
        )
    return fp, issues


def _collect_known_uids(project_dir: Path) -> set[str]:
    known: set[str] = set()
    for p in _iter_project_files(project_dir, include_addons=True):
        if p.suffix == ".uid":
            txt = p.read_text("utf-8", errors="replace").strip()
            known.update(UID_TOKEN_RE.findall(txt))
        elif p.suffix == ".import":
            txt = p.read_text("utf-8", errors="replace")
            for m in re.finditer(r'^uid="(uid://[A-Za-z0-9_]+)"', txt, flags=re.MULTILINE):
                known.add(m.group(1))
        elif p.suffix in (".tscn", ".tres"):
            first = p.read_text("utf-8", errors="replace").splitlines()[:1]
            if first:
                m = re.search(r'\buid="(uid://[A-Za-z0-9_]+)"', first[0])
                if m:
                    known.add(m.group(1))
    return known


def _check_res_exists(project_dir: Path, res_url: str) -> bool:
    clean = res_url.split("::", 1)[0]
    rel = clean.removeprefix("res://")
    return (project_dir / rel).exists()


def _check_tscn_or_tres(
    path: Path,
    project_dir: Path,
    known_uids: set[str],
    fp: ProjectFingerprint,
    *,
    strict_format: bool,
) -> list[Issue]:
    rel = str(path.relative_to(project_dir))
    is_scene = path.suffix == ".tscn"
    text = path.read_text("utf-8", errors="replace")
    lines = text.splitlines()
    issues: list[Issue] = []
    if not lines:
        return [Issue("error", "EMPTY_RESOURCE", rel, 1, "File is empty")]

    first = lines[0].strip()
    expected_tag = "[gd_scene" if is_scene else "[gd_resource"
    if not first.startswith(expected_tag):
        issues.append(Issue("error", "BAD_HEADER", rel, 1, f"Expected header starting with {expected_tag}"))
    else:
        kvs = {m.group(1): _unquote(m.group(2)) for m in HEADER_KV_RE.finditer(first)}
        if kvs.get("format") not in ("3", "4"):
            issues.append(Issue("error", "BAD_FORMAT_VERSION", rel, 1, f"Expected format=3 (or 4 on 4.8), got {kvs.get('format')!r}"))
        if is_scene and fp.godot_minor >= (4, 6) and "load_steps" in kvs:
            sev = "error" if strict_format else "warning"
            issues.append(
                Issue(
                    sev,
                    "LEGACY_LOAD_STEPS",
                    rel,
                    1,
                    "Godot 4.6/4.7 .tscn format=3 drops `load_steps=`; omit it on authored scenes",
                )
            )

    ext_ids: set[str] = set()
    ext_paths: dict[str, str] = {}
    sub_ids: set[str] = set()
    seen_unique_ids: dict[str, int] = {}
    node_paths: set[str] = set()
    node_records: list[dict[str, Any]] = []
    current_node: dict[str, Any] | None = None
    root_seen = False

    for ln_no, raw in enumerate(lines, start=1):
        s = raw.strip()
        if s.startswith("[ext_resource "):
            current_node = None
            kvs = {m.group(1): _unquote(m.group(2)) for m in HEADER_KV_RE.finditer(s)}
            eid = kvs.get("id")
            if eid:
                if eid in ext_ids:
                    issues.append(Issue("error", "DUP_EXT_ID", rel, ln_no, f"Duplicate ext_resource id={eid!r}"))
                ext_ids.add(eid)
            epath = kvs.get("path", "")
            if eid and epath:
                ext_paths[eid] = epath
            if epath.startswith("res://") and not _check_res_exists(project_dir, epath):
                issues.append(Issue("error", "MISSING_RES_PATH", rel, ln_no, f"Missing ext_resource target: {epath}"))
            euid = kvs.get("uid", "")
            if euid.startswith("uid://") and known_uids and euid not in known_uids:
                issues.append(Issue("error", "BROKEN_UID", rel, ln_no, f"Unresolved uid reference: {euid}"))
        elif s.startswith("[sub_resource "):
            current_node = None
            kvs = {m.group(1): _unquote(m.group(2)) for m in HEADER_KV_RE.finditer(s)}
            sid = kvs.get("id")
            if sid:
                if sid in sub_ids:
                    issues.append(Issue("error", "DUP_SUB_ID", rel, ln_no, f"Duplicate sub_resource id={sid!r}"))
                sub_ids.add(sid)
        elif is_scene and s.startswith("[node "):
            kvs = {m.group(1): _unquote(m.group(2)) for m in HEADER_KV_RE.finditer(s)}
            nname = kvs.get("name", "")
            ntype = kvs.get("type", "")
            uid_num = kvs.get("unique_id")
            if uid_num is not None:
                if uid_num in seen_unique_ids:
                    issues.append(
                        Issue(
                            "error",
                            "DUP_UNIQUE_ID",
                            rel,
                            ln_no,
                            f"Duplicate node unique_id={uid_num} (first seen at line {seen_unique_ids[uid_num]})",
                        )
                    )
                else:
                    seen_unique_ids[uid_num] = ln_no
            parent = kvs.get("parent")
            if parent is None:
                if root_seen:
                    issues.append(Issue("error", "MULTIPLE_ROOT_NODES", rel, ln_no, f"Extra root node {nname!r} without parent="))
                root_seen = True
                full_p = "."
                node_paths.add(".")
            else:
                # Allow editing sub-nodes of instanced scenes (parents starting with a known ancestor)
                if parent != "." and parent not in node_paths:
                    # Only flag if the immediate root segment doesn't exist either.
                    top_seg = parent.split("/", 1)[0]
                    if top_seg not in node_paths:
                        issues.append(
                            Issue("error", "BAD_NODE_PARENT", rel, ln_no, f"Node {nname!r} references unknown parent={parent!r}")
                        )
                full_p = nname if parent == "." else f"{parent}/{nname}"
                node_paths.add(full_p)
            current_node = {
                "name": nname,
                "type": ntype,
                "parent": parent,
                "path": full_p,
                "line": ln_no,
                "has_instance": "instance" in kvs,
                "props": {},
            }
            node_records.append(current_node)
        elif s.startswith("["):
            current_node = None
        elif current_node is not None:
            pm = PROP_ASSIGN_RE.match(s)
            if pm:
                current_node["props"][pm.group(1)] = pm.group(2).strip()

    # Check dangling ExtResource/SubResource references
    for ln_no, raw in enumerate(lines, start=1):
        for m in EXT_REF_RE.finditer(raw):
            if m.group(1) not in ext_ids:
                issues.append(Issue("error", "DANGLING_EXT_REF", rel, ln_no, f'Dangling ExtResource("{m.group(1)}")'))
        for m in SUB_REF_RE.finditer(raw):
            if m.group(1) not in sub_ids:
                issues.append(Issue("error", "DANGLING_SUB_REF", rel, ln_no, f'Dangling SubResource("{m.group(1)}")'))

    if is_scene and node_records:
        issues.extend(_check_scene_advisories(rel, text, node_records, ext_paths, project_dir, fp))

    return issues


def _ancestor_paths(parent: str | None) -> list[str]:
    if parent is None:
        return []
    if parent == ".":
        return ["."]
    parts = parent.split("/")
    out = ["."]
    for i in range(1, len(parts) + 1):
        out.append("/".join(parts[:i]))
    return out


def _check_scene_advisories(
    rel: str,
    scene_text: str,
    nodes: list[dict[str, Any]],
    ext_paths: dict[str, str],
    project_dir: Path,
    fp: ProjectFingerprint,
) -> list[Issue]:
    """Strictly non-blocking `severity='info'` visual/UI polish advisories."""
    advisories: list[Issue] = []
    node_types = {str(n["path"]): str(n["type"]) for n in nodes}
    tol = 4.0

    # 1. UI_OUTWARD_CLIP — text/container/button controls explicitly pushed past parent/viewport edge.
    for n in nodes:
        ntype = str(n["type"])
        if ntype not in UI_CLIP_CONTROL_TYPES:
            continue
        props: dict[str, str] = n["props"]
        if props.get("layout_mode") == "2":
            continue  # Container-managed child rect
        parent = n["parent"]
        ancestors = _ancestor_paths(parent)
        if any(node_types.get(ap) in UI_CLIP_SKIP_ANCESTORS for ap in ancestors):
            continue
        parent_type = node_types.get(parent, "") if parent is not None else ""
        if parent_type in UI_CONTAINER_TYPES:
            continue

        is_viewport_anchored = parent_type in ("CanvasLayer", "Control")
        a_left = _parse_float(props.get("anchor_left")) or 0.0
        a_right = _parse_float(props.get("anchor_right")) or 0.0
        a_bottom = _parse_float(props.get("anchor_bottom")) or 0.0
        o_left = _parse_float(props.get("offset_left"))
        o_right = _parse_float(props.get("offset_right"))
        o_bottom = _parse_float(props.get("offset_bottom"))

        reason: str | None = None
        if a_right >= 0.99 and o_right is not None and o_right > tol:
            reason = f"anchor_right={a_right:g} with outward offset_right={o_right:g}"
        elif a_bottom >= 0.99 and o_bottom is not None and o_bottom > tol:
            reason = f"anchor_bottom={a_bottom:g} with outward offset_bottom={o_bottom:g}"
        elif is_viewport_anchored and a_left <= 0.01 and o_left is not None and o_left < -tol:
            reason = f"anchor_left={a_left:g} with outward offset_left={o_left:g}"
        elif (
            is_viewport_anchored
            and a_right <= 0.01
            and o_right is not None
            and o_right > fp.viewport_width + tol
        ):
            reason = (
                f"unanchored offset_right={o_right:g} exceeds viewport_width={fp.viewport_width}"
            )
        elif (
            is_viewport_anchored
            and a_bottom <= 0.01
            and o_bottom is not None
            and o_bottom > fp.viewport_height + tol
        ):
            reason = (
                f"unanchored offset_bottom={o_bottom:g} exceeds viewport_height={fp.viewport_height}"
            )

        if reason:
            advisories.append(
                Issue(
                    "info",
                    "UI_OUTWARD_CLIP",
                    rel,
                    int(n["line"]),
                    f"{ntype} {n['name']!r} may clip outside viewport ({reason}); "
                    "wrap HUD corners in edge-anchored MarginContainer",
                )
            )

    # 2. MAIN_3D_NO_LIGHT_OR_ENV — strictly gated to static 3D `run/main_scene` without sub-scenes or procedural env scripts.
    if fp.main_scene and fp.main_scene.startswith("res://"):
        main_rel = fp.main_scene.removeprefix("res://").replace("\\", "/")
        if rel.replace("\\", "/") == main_rel:
            root_type = str(nodes[0]["type"])
            has_3d_content = any(n["type"] in ("Camera3D", "MeshInstance3D") for n in nodes)
            has_subscenes = any(bool(n["has_instance"]) for n in nodes)
            has_env_or_light = any(
                n["type"] == "WorldEnvironment" or n["type"] in LIGHT3D_TYPES for n in nodes
            )
            if root_type in NODE3D_ROOT_TYPES and has_3d_content and not has_subscenes and not has_env_or_light:
                has_procedural = bool(
                    "GDScript" in scene_text and PROCEDURAL_ENV_RE.search(scene_text)
                )
                if not has_procedural:
                    for n in nodes:
                        scr_val = n["props"].get("script", "")
                        sm = EXT_REF_RE.search(scr_val)
                        if not sm:
                            continue
                        spath = ext_paths.get(sm.group(1), "")
                        if spath.startswith("res://") and spath.endswith(".gd"):
                            disk = project_dir / spath.removeprefix("res://")
                            if disk.is_file() and PROCEDURAL_ENV_RE.search(
                                disk.read_text("utf-8", errors="replace")
                            ):
                                has_procedural = True
                                break
                if not has_procedural:
                    advisories.append(
                        Issue(
                            "info",
                            "MAIN_3D_NO_LIGHT_OR_ENV",
                            rel,
                            1,
                            "3D main scene has no WorldEnvironment or Light3D "
                            "(ignore if intentionally unlit or configured via autoload)",
                        )
                    )

    return advisories


def _check_gdscript(
    path: Path,
    project_dir: Path,
    known_uids: set[str],
    *,
    enforce_48_gates: bool,
    require_uids: bool,
) -> list[Issue]:
    rel = str(path.relative_to(project_dir))
    text = path.read_text("utf-8", errors="replace")
    lines = text.splitlines()
    issues: list[Issue] = []

    if require_uids and not (path.parent / f"{path.name}.uid").is_file():
        issues.append(Issue("error", "MISSING_UID_SIDECAR", rel, None, f"Missing mandatory .uid sidecar ({path.name}.uid)"))

    top_class: str | None = None
    top_extends: str | None = None
    inner_classes: list[tuple[int, str, str]] = []
    in_triple: str | None = None
    triple_started_standalone = False
    paren_depth = 0

    for ln_no, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if in_triple is not None:
            if in_triple in raw and raw.count(in_triple) % 2 == 1:
                # Close multi-line triple-quoted literal
                in_triple = None
                triple_started_standalone = False
            continue

        if not stripped or stripped.startswith("#"):
            continue

        # Detect Godot 4.8 RC2 forbidden standalone string-literal comments (top-level or block body).
        if paren_depth == 0:
            if stripped.startswith(('"""', "'''")):
                delim = stripped[:3]
                if enforce_48_gates:
                    issues.append(
                        Issue(
                            "error",
                            "GD48_STANDALONE_STRING",
                            rel,
                            ln_no,
                            "Standalone triple-quoted string literal comment is disallowed in Godot 4.8+; use `#` or `##`",
                        )
                    )
                rest = stripped[3:]
                if delim not in rest:
                    in_triple = delim
                    triple_started_standalone = True
                continue
            if STANDALONE_SINGLE_STR_RE.match(raw):
                if enforce_48_gates:
                    issues.append(
                        Issue(
                            "error",
                            "GD48_STANDALONE_STRING",
                            rel,
                            ln_no,
                            "Standalone string literal comment is disallowed in Godot 4.8+; use `#` or `##`",
                        )
                    )
                continue

        # Track opening multi-line triple strings assigned to variables/expressions.
        for tm in TRIPLE_DELIM_RE.finditer(raw):
            delim = tm.group(1)
            if in_triple is None:
                in_triple = delim
            elif in_triple == delim:
                in_triple = None
        if in_triple is not None:
            continue

        # Simple bracket depth tracking (ignoring comment tail) for multi-line arrays/calls.
        code_part = raw.split("#", 1)[0]
        paren_depth = max(
            0,
            paren_depth
            + code_part.count("(")
            + code_part.count("[")
            + code_part.count("{")
            - code_part.count(")")
            - code_part.count("]")
            - code_part.count("}"),
        )

        # Godot 3 syntax traps
        for pat, msg in GODOT3_TRAPS:
            if pat.search(raw):
                issues.append(Issue("error", "GODOT3_SYNTAX", rel, ln_no, msg))

        # class_name / extends / inner class tracking for 4.8 self-inheritance gate
        cm = CLASS_NAME_RE.match(raw)
        if cm and not raw.startswith((" ", "\t")):
            top_class = cm.group(1)
        em = EXTENDS_TOP_RE.match(raw)
        if em and not raw.startswith((" ", "\t")):
            top_extends = em.group(1)
        im = INNER_CLASS_RE.match(raw)
        if im:
            inner_classes.append((ln_no, im.group(1), im.group(2)))

        # Literal load("res://...") / preload("res://...")
        for lm in LOAD_RES_RE.finditer(raw):
            rpath = lm.group(1)
            if not _check_res_exists(project_dir, rpath):
                issues.append(Issue("error", "MISSING_RES_PATH", rel, ln_no, f"Missing loaded resource: {rpath}"))

        # Literal uid:// checks (only when known UIDs exist in project)
        if known_uids:
            for um in UID_TOKEN_RE.finditer(raw):
                if um.group(0) not in known_uids:
                    issues.append(Issue("error", "BROKEN_UID", rel, ln_no, f"Unresolved uid reference: {um.group(0)}"))

    _ = triple_started_standalone
    inner_names = {name for _, name, _ in inner_classes}
    if enforce_48_gates:
        if top_extends and top_extends.split(".", 1)[0] in inner_names:
            issues.append(
                Issue(
                    "error",
                    "GD48_SELF_INNER_INHERIT",
                    rel,
                    1,
                    f"Script extends its own inner class {top_extends!r} (disallowed in Godot 4.8+)",
                )
            )
        for ln_no, iname, base in inner_classes:
            if base == iname:
                issues.append(
                    Issue("error", "GD48_SELF_INNER_INHERIT", rel, ln_no, f"Inner class {iname!r} extends itself")
                )
            elif top_class and base == top_class:
                issues.append(
                    Issue(
                        "warning",
                        "GD48_INNER_EXTENDS_OUTER",
                        rel,
                        ln_no,
                        f"Inner class {iname!r} extends enclosing class {top_class!r}; verify cyclic inheritance under Godot 4.8",
                    )
                )

    return issues


def _check_csharp_and_exports(project_dir: Path, fp: ProjectFingerprint) -> list[Issue]:
    issues: list[Issue] = []
    cs_files = [p for p in _iter_project_files(project_dir) if p.suffix == ".cs"]
    csproj_files = [p for p in _iter_project_files(project_dir) if p.suffix == ".csproj"]
    fp.has_csharp = bool(cs_files or csproj_files)

    min_net = 10 if fp.godot_minor >= (4, 8) else 8
    for cp in csproj_files:
        rel = str(cp.relative_to(project_dir))
        txt = cp.read_text("utf-8", errors="replace")
        for m in TFM_RE.finditer(txt):
            for tfm in (t.strip() for t in m.group(1).split(";") if t.strip()):
                fp.csharp_tfms.append(tfm)
                nm = re.match(r"^net(\d+)\.(\d+)", tfm)
                if nm and int(nm.group(1)) < min_net:
                    issues.append(
                        Issue(
                            "error",
                            "CSHARP_TFM_TOO_OLD",
                            rel,
                            None,
                            f"TargetFramework {tfm!r} below minimum net{min_net}.0 for Godot {fp.godot_minor[0]}.{fp.godot_minor[1]}",
                        )
                    )

    ep = project_dir / "export_presets.cfg"
    if ep.is_file():
        parser = configparser.RawConfigParser()
        try:
            parser.read_string(ep.read_text("utf-8", errors="replace"))
        except configparser.Error as exc:
            issues.append(Issue("error", "BAD_EXPORT_PRESETS", "export_presets.cfg", None, str(exc)))
            return issues

        warned_web_stretch = False
        for sec in parser.sections():
            if re.fullmatch(r"preset\.\d+", sec):
                pname = _unquote(parser.get(sec, "name", fallback=""))
                platform = _unquote(parser.get(sec, "platform", fallback=""))
                opt_sec = f"{sec}.options"
                thread_sup = None
                if parser.has_section(opt_sec) and parser.has_option(opt_sec, "variant/thread_support"):
                    thread_sup = parser.get(opt_sec, "variant/thread_support").strip().lower() == "true"
                fp.export_presets.append(
                    {"section": sec, "name": pname, "platform": platform, "thread_support": thread_sup}
                )
                if platform.lower() == "web":
                    if fp.has_csharp:
                        issues.append(
                            Issue(
                                "error",
                                "CSHARP_WEB_UNSUPPORTED",
                                "export_presets.cfg",
                                None,
                                f"Web preset {pname!r} is incompatible with C# (.cs/.csproj); Godot 4.7/4.8 has no official C# Web export",
                            )
                        )
                    if thread_sup is True:
                        issues.append(
                            Issue(
                                "warning",
                                "WEB_THREADS_COOP_COEP",
                                "export_presets.cfg",
                                None,
                                f"Web preset {pname!r} enables variant/thread_support=true (requires COOP/COEP HTTP headers)",
                            )
                        )
                    if not warned_web_stretch and (
                        not fp.stretch_mode or fp.stretch_mode.lower() == "disabled"
                    ):
                        warned_web_stretch = True
                        issues.append(
                            Issue(
                                "info",
                                "WEB_MISSING_STRETCH_MODE",
                                "project.godot",
                                None,
                                f"Web preset {pname!r} has no responsive display/window/stretch/mode "
                                "(consider 'canvas_items' + 'expand' to avoid browser viewport HUD clipping)",
                            )
                        )
            # Credential hygiene check
            for k, v in parser.items(sec):
                if any(tok in k.lower() for tok in ("password", "api_key", "secret", "keystore_pass")):
                    cleaned = _unquote(v)
                    if cleaned and not cleaned.startswith("${"):
                        issues.append(
                            Issue(
                                "error",
                                "PLAINTEXT_EXPORT_SECRET",
                                "export_presets.cfg",
                                None,
                                f"Possible plaintext secret in [{sec}] {k}; move secrets to gitignored .godot/export_credentials.cfg",
                            )
                        )

    return issues


def check_godot_project(
    project_dir: Path,
    *,
    strict_format: bool = True,
    enforce_48_gates: bool = True,
    require_uids: bool = False,
) -> dict[str, Any]:
    """Run all deterministic static checks on a Godot 4 project directory."""
    root = project_dir.resolve()
    fp, issues = fingerprint_project(root)
    known_uids = _collect_known_uids(root)

    files_checked = {"tscn": 0, "tres": 0, "gd": 0, "gdshader": 0, "cs": 0}
    for p in _iter_project_files(root):
        if p.suffix == ".tscn":
            files_checked["tscn"] += 1
            issues.extend(_check_tscn_or_tres(p, root, known_uids, fp, strict_format=strict_format))
        elif p.suffix == ".tres":
            files_checked["tres"] += 1
            issues.extend(_check_tscn_or_tres(p, root, known_uids, fp, strict_format=strict_format))
        elif p.suffix == ".gd":
            files_checked["gd"] += 1
            issues.extend(
                _check_gdscript(
                    p, root, known_uids, enforce_48_gates=enforce_48_gates, require_uids=require_uids
                )
            )
        elif p.suffix == ".gdshader":
            files_checked["gdshader"] += 1
        elif p.suffix == ".cs":
            files_checked["cs"] += 1

    issues.extend(_check_csharp_and_exports(root, fp))
    err_count = sum(1 for i in issues if i.severity == "error")
    warn_count = sum(1 for i in issues if i.severity == "warning")
    info_count = sum(1 for i in issues if i.severity == "info")
    return {
        "ok": err_count == 0,
        "project_dir": str(root),
        "fingerprint": fp.to_dict(),
        "files_checked": files_checked,
        "known_uids_count": len(known_uids),
        "error_count": err_count,
        "warning_count": warn_count,
        "advisory_count": info_count,
        "issues": [i.to_dict() for i in issues],
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("project_dir", type=Path, default=Path("."), nargs="?")
    ap.add_argument("--no-strict-format", action="store_true")
    ap.add_argument("--no-48-gates", action="store_true")
    ap.add_argument("--require-uids", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    rep = check_godot_project(
        args.project_dir,
        strict_format=not args.no_strict_format,
        enforce_48_gates=not args.no_48_gates,
        require_uids=args.require_uids,
    )
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        status = "PASS" if rep["ok"] else "FAIL"
        fp = rep["fingerprint"]
        print(
            f"Godot Static Check: {status} | Godot {fp['godot_minor'][0]}.{fp['godot_minor'][1]} "
            f"| renderer={fp['renderer']} | physics={fp['physics_3d']} "
            f"| errors={rep['error_count']} warnings={rep['warning_count']} advisories={rep['advisory_count']}"
        )
        for it in rep["issues"]:
            loc = f"{it['file']}:{it['line']}" if it["line"] else it["file"]
            print(f"  [{it['severity'].upper():7}] {it['code']} {loc} — {it['message']}")
    raise SystemExit(0 if rep["ok"] else 1)


if __name__ == "__main__":
    main()
