"""Optional naming checks (configured by a profile; the core enforces no convention).

Checks run only when a profile (``package.profile``) or a ``package.naming`` section activates them. Generic settings
(``NamingConfig``): ``view_name_regex``, ``label_regex``, ``exposed_suffix``, ``calc_prefixes``, ``param_prefix``,
``external_names``. Everything else is a *plugin*: ``naming.plugin: <name>`` loads the module ``dsp_gv.naming_<name>``
(a dotted module path only with ``DSP_GV_ALLOW_MODULE_PLUGINS=1``) that provides ``check(view, naming) -> [(level, code, where, message)]`` and reads its own
settings from ``naming.options``. Plugins are how an organisation encodes a richer convention (e.g. type letters, layering rules).
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from . import ir
from .ir import View


@dataclass
class NamingConfig:
    enabled: bool = True
    solution: Optional[str] = None              # free value a convention may embed in names; passed to the plugin
    exposed_suffix: str = ""                    # views with this suffix must be consumption.external (and get it automatically)
    view_name_regex: Optional[str] = None       # view names must match (checked without the exposed suffix)
    label_regex: Optional[str] = None           # business names must match
    calc_prefixes: tuple = ()                   # calculated columns should start with one of these (hint)
    param_prefix: Optional[str] = None          # view parameters should start with this (hint)
    external_names: tuple = ()                  # regexes of names that are not checked at all
    plugin: Optional[str] = None                # extra convention module, see module docstring
    options: dict = field(default_factory=dict)  # settings for the plugin

    @staticmethod
    def from_dict(d: dict) -> "NamingConfig":
        c = NamingConfig()
        for k, v in (d or {}).items():
            if not hasattr(c, k):
                raise ValueError(f"naming: unknown setting {k!r}")
            setattr(c, k, tuple(v) if isinstance(getattr(c, k), tuple) else v)
        for rx in (c.view_name_regex, c.label_regex, *c.external_names):
            if rx:
                try:
                    re.compile(rx)
                except re.error as e:
                    raise ValueError(f"naming: invalid regular expression {rx!r}: {e}") from None
        if c.plugin:
            load_plugin(c.plugin)
        return c


def load_plugin(name: str):
    """Import ``dsp_gv.naming_<name>``; the module must define ``check``. A dotted module path (any importable module) is only
    accepted when the environment variable ``DSP_GV_ALLOW_MODULE_PLUGINS=1`` is set - a profile must not be able to run arbitrary code by default."""
    if "." in name:
        if os.environ.get("DSP_GV_ALLOW_MODULE_PLUGINS") != "1":
            raise ValueError(f"naming plugin {name!r}: dotted module paths need DSP_GV_ALLOW_MODULE_PLUGINS=1 (only trusted profiles!)")
        cands = [name]
    else:
        cands = [f"{__package__}.naming_{name}"]
    for mod in cands:
        try:
            found = importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            continue
        try:
            m = importlib.import_module(mod)
        except ImportError as e:                       # the plugin exists but one of its own imports fails: say so
            raise ValueError(f"naming plugin {name!r}: module {mod} cannot be imported ({e})") from None
        if not hasattr(m, "check"):
            raise ValueError(f"naming plugin {name!r}: module {mod} has no check(view, naming)")
        return m
    raise ValueError(f"naming plugin {name!r} not found (looked for: {', '.join(cands)})")


def check_view(view: View, cfg: NamingConfig) -> list[tuple[str, str, str, str]]:
    """-> [(level, code, where, message)]; generic checks (N001) plus the plugin's findings."""
    if not cfg.enabled:
        return []
    if any(re.match(p, view.name) for p in cfg.external_names):
        return []
    out: list[tuple[str, str, str, str]] = []
    exposed = bool(cfg.exposed_suffix and view.name.endswith(cfg.exposed_suffix))
    core = view.name[: -len(cfg.exposed_suffix)] if exposed else view.name
    if cfg.view_name_regex and not re.match(cfg.view_name_regex, core):
        out.append(("warning", "N001", view.name, f"name {core!r} does not match {cfg.view_name_regex!r}"))
    if cfg.label_regex and not re.match(cfg.label_regex, view.label or ""):
        out.append(("warning", "N001", view.name, f"business name {view.label!r} does not match {cfg.label_regex!r}"))
    if exposed and not view.external:
        out.append(("warning", "N001", view.name, f"exposed ({cfg.exposed_suffix}) view needs @DataWarehouse.consumption.external = true"))
    if cfg.calc_prefixes:
        for n in view.nodes:
            if n.kind == ir.CALC:
                for c in n.columns:
                    if c.expression and c.name == c.new_name and c.expression != c.new_name and c.expression.strip('"') != c.new_name \
                            and not c.new_name.startswith(tuple(cfg.calc_prefixes)):
                        out.append(("info", "N001", f"{view.name}/{n.name}.{c.new_name}", f"calculated column without prefix {'/'.join(cfg.calc_prefixes)}"))
    if cfg.param_prefix:
        for p in view.output.parameters:
            if not p.name.startswith(cfg.param_prefix):
                out.append(("info", "N001", f"{view.name}/param {p.name}", f"parameter without prefix {cfg.param_prefix}"))
    if cfg.plugin:
        out += load_plugin(cfg.plugin).check(view, cfg)
    return out
