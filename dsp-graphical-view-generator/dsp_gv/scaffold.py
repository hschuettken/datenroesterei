"""``dsp_gv new``: create a project skeleton (profile stub, synthetic source export, first spec) that builds out of the box."""
from __future__ import annotations

import json
import os
import re

SOURCE_NAME = "EXAMPLE_ORDERS"

SOURCE_CSN = {
    "definitions": {
        SOURCE_NAME: {
            "kind": "entity",
            "@EndUserText.label": "Example orders (replace with your real source export)",
            "@ObjectModel.modelingPattern": {"#": "DATA_STRUCTURE"},
            "@ObjectModel.supportedCapabilities": [{"#": "DATA_STRUCTURE"}],
            "elements": {
                "ORDER_ID": {"@EndUserText.label": "Order", "type": "cds.String", "length": 10, "key": True, "notNull": True},
                "REGION": {"@EndUserText.label": "Region", "type": "cds.String", "length": 4},
                "ORDER_DATE": {"@EndUserText.label": "Order date", "type": "cds.Date"},
                "AMOUNT": {"@EndUserText.label": "Amount", "type": "cds.Decimal", "precision": 17, "scale": 2},
            },
        }
    }
}

SPEC = '''# First spec for project {name_q}. Build:  python3 -m dsp_gv build specs/01_first_view.yaml -o out/01_first_view
# Full format reference: docs/spec-format.md (every op with a minimal example).
package:
  name: {pkg}
  space: {space}                 # target space (documentation; cross-space sources need `space:` per source)
  profile: {profile}             # settings outside the core, see profiles/{profile}.yaml
  catalog:                       # REAL source exports (Data Builder -> export CSN/JSON); the synthetic example sits in sources/
    - ../sources/*.csn.json
  timestamps:                    # modificationDate/deploymentDate of the sources (from a real export, else DSP reports "source changed")
    {source}: {{mod: 1700000000000, dep: 1700000000001, status: "1"}}
views:
  - view: {view1}
    label: "{view1} label"
    usage: relational            # relational | dimension | fact | fact_legacy | text | hierarchy | hierarchy_dir
    description: "Orders of one region, reduced to four columns"
    sources:
      o: {{object: {source}}}
    pipeline:
      - {{id: p1, op: project, from: o}}                                   # all columns
      - {{id: f1, op: filter,  from: p1, where: "REGION = 'EU'"}}          # a filter sees only the columns of its direct predecessor
      - {{id: p2, op: project, from: f1, keep: [ORDER_ID, REGION, ORDER_DATE, AMOUNT]}}
    output:
      from: p2
      keys: [ORDER_ID]
'''

PROFILE = '''# Profile "{profile}": everything that is specific to this project and does not belong into the core.
# Activate in a spec with `package: {{profile: {profile}}}` or on the command line with `--profile {profile}`.
description: {name_q}
# naming:                    # optional name checks (warnings), see docs/spec-format.md; without this section nothing is enforced
#   view_name_regex: '^[A-Z][A-Za-z0-9]*$'
#   exposed_suffix: _EXP     # views with this suffix get consumption.external automatically
#   calc_prefixes: [Calc_]
#   param_prefix: P_
# spaces: {{OBJECT: SPACE}}    # object -> space, for cross-space sources (can also live in specs/_spaces.yaml)
# comment_header: |-         # template for @DataWarehouse.comment, placeholder {{description}}
#   /* Description: {{description}} */
'''

SPACES = '''# Object -> space map of the project, flat {OBJECT: SPACE}. Needed for sources that live in another space than the package:
# a cross-space source WITHOUT its space prefix fails in DSP with "depends on following missing objects".
# The object must also be shared with the target space in the source space.
# Example:
# SOURCE_VIEW: OTHER_SPACE
'''

README = '''# {name_plain} - DSP graphical views

Skeleton created by `python3 -m dsp_gv new`. Workflow:

1. Put REAL exports of the source objects (Data Builder -> export CSN/JSON) into `sources/` and delete the synthetic `{source}` example.
2. Adjust `specs/01_first_view.yaml` (sources, pipeline, output); `profiles/{profile}.yaml` holds project settings.
3. `python3 -m dsp_gv build specs/01_first_view.yaml -o out/01_first_view` (errors stop the build, `-v` shows hints).
4. `python3 -m dsp_gv validate out/01_first_view/*.json`
5. Import ONE small package in DSP first (Data Builder -> Import CSN/JSON), open it graphically, deploy; then the rest in the order given
   in `out/<package>/README_import_order.md` (dependencies first; cross-space sources must be shared with the target space).
'''


def slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
    return s or "project"


def create(target: str, name: str, space: str = "MY_SPACE", profile: str | None = None, force: bool = False) -> list[str]:
    """Create the skeleton below ``target``; returns the created files. Existing files are never overwritten unless ``force``."""
    profile = slug(profile).lower() if profile else slug(name).lower()
    q = json.dumps(name)                        # YAML-safe quoted string (JSON strings are valid YAML)
    plain = name.replace("\n", " ")
    pkg = slug(name).upper() + "_01"
    view1 = ("".join(w.capitalize() for w in re.split(r"[^A-Za-z0-9]+", name) if w) or "Project") + "Orders"
    files = {
        "README.md": README.format(name_plain=plain, source=SOURCE_NAME, profile=profile),
        f"profiles/{profile}.yaml": PROFILE.format(name_q=q, profile=profile),
        "sources/EXAMPLE_ORDERS.csn.json": json.dumps(SOURCE_CSN, indent=1) + "\n",
        "specs/01_first_view.yaml": SPEC.format(name_q=q, pkg=pkg, space=space, profile=profile, source=SOURCE_NAME, view1=view1),
        "specs/_spaces.yaml": SPACES,
    }
    created = []
    for rel, text in files.items():
        path = os.path.join(target, rel)
        if os.path.exists(path) and not force:
            raise FileExistsError(f"{path} exists (use --force to overwrite)")
    for rel, text in files.items():
        path = os.path.join(target, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        created.append(path)
    return created
