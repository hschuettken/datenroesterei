"""Profiles: customer- or project-specific settings that live outside the core.

A profile is a small YAML/JSON file ``profiles/<name>.yaml``::

    description: free text
    naming:                # NamingConfig fields (see naming.py); without it no name checks run
      solution: SALES
      exposed_suffix: _EXP
    spaces: {OBJECT: SPACE}   # object -> space map (cross-space sources), optional
    comment_header: |-        # template for @DataWarehouse.comment, placeholder {description}, optional

Selection: ``package.profile: <name>`` in the spec, or ``--profile`` on the command line. ``NAME:SOLUTION`` sets
``naming.solution`` on top. Settings in the spec's ``package`` section (``naming``, ``spaces``, ``comment_header``,
``solution``) override the profile. Without any profile the core runs without naming checks.

Search order for ``<name>``: an explicit file path; ``profiles/`` next to the spec and in its parent folders
(up to five levels); ``profiles/`` in the tool folder; every folder in ``$DSP_GV_PROFILES`` (os.pathsep-separated).
"""
from __future__ import annotations

import os
import re
from typing import Optional

from .naming import NamingConfig

TOOL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE_KEYS = {"description", "naming", "spaces", "comment_header"}


class ProfileError(ValueError):
    pass


def split_ref(ref: str) -> tuple[str, Optional[str]]:
    """'name:SOLUTION' -> ('name', 'SOLUTION'); 'dir/file.yaml:SOLUTION' -> ('dir/file.yaml', 'SOLUTION')."""
    m = re.match(r"^(.*\.(?:ya?ml|json)):([A-Za-z0-9_]+)$", ref)
    if m:
        return m[1], m[2]
    if ref.endswith((".yaml", ".yml", ".json")) or os.sep in ref or "/" in ref:
        return ref, None
    name, _, sol = ref.partition(":")
    return name, (sol or None)


def search_dirs(base_dir: str) -> list[str]:
    dirs, d = [], os.path.abspath(base_dir)
    for _ in range(5):
        dirs.append(os.path.join(d, "profiles"))
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    dirs.append(os.path.join(TOOL_ROOT, "profiles"))
    dirs += [p for p in os.environ.get("DSP_GV_PROFILES", "").split(os.pathsep) if p]
    out: list[str] = []
    for d in dirs:
        if d not in out:
            out.append(d)
    return out


def find_profile(name: str, base_dir: str = ".") -> str:
    if name.endswith((".yaml", ".yml", ".json")) or os.sep in name or "/" in name:
        for cand in (name, os.path.join(base_dir, name)):
            if os.path.isfile(cand):
                return cand
        raise ProfileError(f"profile file {name!r} not found")
    tried = []
    for d in search_dirs(base_dir):
        for ext in (".yaml", ".yml", ".json"):
            p = os.path.join(d, name + ext)
            tried.append(p)
            if os.path.isfile(p):
                return p
    raise ProfileError(f"profile {name!r} not found (looked in: {', '.join(search_dirs(base_dir))})")


def load_profile(ref: str, base_dir: str = ".") -> dict:
    """Load a profile by reference (``name``, ``name:SOLUTION`` or file path); returns the profile dict."""
    from .spec import load_spec
    name, sol = split_ref(ref)
    path = find_profile(name, base_dir)
    d = load_spec(path) or {}
    unknown = set(d) - PROFILE_KEYS
    if unknown:
        raise ProfileError(f"{path}: unknown profile keys {sorted(unknown)} (allowed: {sorted(PROFILE_KEYS)})")
    d = dict(d)
    d["naming"] = dict(d.get("naming") or {})
    if sol:
        d["naming"]["solution"] = sol
    d["_path"] = path
    return d


def list_profiles(base_dir: str = ".") -> list[tuple[str, str, str]]:
    """-> [(name, path, description)] of all profiles found on the search path (first hit per name wins)."""
    from .spec import load_spec
    seen: dict[str, tuple[str, str, str]] = {}
    for d in search_dirs(base_dir):
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            stem, ext = os.path.splitext(fn)
            if ext in (".yaml", ".yml", ".json") and stem not in seen:
                try:
                    desc = (load_spec(os.path.join(d, fn)) or {}).get("description", "")
                except Exception as e:  # pragma: no cover - broken file is reported, not fatal
                    desc = f"(unreadable: {e})"
                seen[stem] = (stem, os.path.join(d, fn), str(desc).strip().splitlines()[0] if desc else "")
    return list(seen.values())


def resolve_package(pkgspec: dict, base_dir: str, default_profile: Optional[str] = None) -> NamingConfig:
    """Merge profile + package settings into ``pkgspec`` (in place: ``spaces``, ``comment_header``) and return the NamingConfig.

    Precedence: package section > profile > core default (naming disabled)."""
    ref = pkgspec.get("profile") or default_profile
    prof = load_profile(ref, base_dir) if ref else {"naming": {}, "spaces": {}}
    spaces = dict(prof.get("spaces") or {})
    spaces.update(pkgspec.get("spaces") or {})
    pkgspec["spaces"] = spaces
    if prof.get("comment_header") and not pkgspec.get("comment_header"):
        pkgspec["comment_header"] = prof["comment_header"]
    naming = dict(prof.get("naming") or {})
    naming.update(pkgspec.get("naming") or {})
    if pkgspec.get("solution"):
        if not (naming or ref):
            raise ProfileError("package.solution needs a profile or a naming section (the core has no built-in convention)")
        naming["solution"] = pkgspec["solution"]
    if not naming and not ref:
        return NamingConfig(enabled=False)
    if not naming:                         # profile without naming section: no name checks
        return NamingConfig(enabled=False)
    return NamingConfig.from_dict(naming)
