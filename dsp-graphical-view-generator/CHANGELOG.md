# Changelog

## 0.3.0

First public version.

* Spec (YAML/JSON) -> import-ready CSN with `editorSettings.<View>.uiModel`: project, filter, calc, aggregate, join, union, associations, hierarchies, parameters, cross-space sources.
* Parser and round trip, validator (rules V001-V023, optional naming rules N001/N002), straight-arrow layout.
* Profiles for project-specific settings (naming, object->space map, comment header); the core has no built-in convention.
* CLI `build|inspect|validate|roundtrip|corpus|new|profiles`; `new` creates a project skeleton.
* Examples with synthetic sources, tests without pytest (`python3 tests/run_all.py`).
