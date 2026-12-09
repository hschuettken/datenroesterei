"""Profiles (core runs without any), the CLI and the `new` command."""
import io
import json
import os
import tempfile
from contextlib import redirect_stderr, redirect_stdout

import pytest_free as pf
from helpers import ROOT, TEXT_SPEC, build
from dsp_gv import cli, emitter, naming, profiles, spec, validator

EXAMPLES = os.path.join(ROOT, "examples")
NAMING_PROFILE = os.path.join(EXAMPLES, "profiles", "example-naming.yaml")


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


def test_core_runs_without_profile():
    """No profile -> no naming checks, no implicit 'exposed' suffix, no plugin."""
    r = build([dict(TEXT_SPEC, view="Whatever_EXP", label="anything (with parens)")])
    assert r.naming.enabled is False and r.naming.exposed_suffix == ""
    v = r.package.views[0]
    assert v.external is False
    issues = validator.validate_view(v, r.naming if r.naming.enabled else None)
    assert [i for i in issues if i.code.startswith("N") or i.level == "error"] == []     # no naming (N...) findings, no errors


def test_solution_without_profile_is_rejected():
    pf.raises(profiles.ProfileError, "profile", lambda: build([TEXT_SPEC], package={"solution": "SALES"}))


def test_unknown_profile_and_unknown_key():
    pf.raises(profiles.ProfileError, "not found", lambda: build([TEXT_SPEC], package={"profile": "does-not-exist"}))
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "bad.json")
        json.dump({"nameing": {}}, open(p, "w"))
        pf.raises(profiles.ProfileError, "unknown profile keys", lambda: profiles.load_profile(p))


def _names(view_name, label, cfg, **kw):
    """Generic naming findings for a minimal view with the given name/label."""
    v = build([dict(TEXT_SPEC, view=view_name, label=label)], package={"profile": NAMING_PROFILE}).package.views[0]   # profile sets external for *_EXP
    return [m for _, _, _, m in naming.check_view(v, cfg)]


def test_profile_activates_naming_and_exposure():
    prof = profiles.load_profile(NAMING_PROFILE)
    cfg = naming.NamingConfig.from_dict(prof["naming"])
    assert cfg.exposed_suffix == "_EXP" and cfg.view_name_regex and cfg.plugin is None
    assert _names("Orders", "Orders", cfg) == []
    assert _names("Orders_EXP", "Orders", cfg) == []                            # suffix is stripped before the regex
    assert any("does not match" in m for m in _names("orders_raw", "Orders", cfg))   # not PascalCase
    assert any("business name" in m for m in _names("Orders", "Orders (old)", cfg))  # parentheses
    off = naming.NamingConfig(enabled=False)
    assert _names("whatever_x", "x (y)", off) == []
    assert _names("sap.sac.Foo", "x", naming.NamingConfig.from_dict({"view_name_regex": "^X", "external_names": ["^sap\\.sac\\."]})) == []


def test_naming_config_errors():
    pf.raises(ValueError, "unknown setting", lambda: naming.NamingConfig.from_dict({"nope": 1}))
    pf.raises(ValueError, "invalid regular expression", lambda: naming.NamingConfig.from_dict({"view_name_regex": "("}))
    pf.raises(ValueError, "not found", lambda: naming.NamingConfig.from_dict({"plugin": "does_not_exist"}))
    pf.raises(ValueError, "DSP_GV_ALLOW_MODULE_PLUGINS", lambda: naming.NamingConfig.from_dict({"plugin": "os.path"}))


def test_calc_and_parameter_prefix_hints():
    res = spec.build_file(os.path.join(EXAMPLES, "04_advanced.yaml"), profile=NAMING_PROFILE)
    hints = [m for v in res.package.views for _, _, _, m in naming.check_view(v, res.naming)]
    assert any("calculated column without prefix" in m for m in hints)           # AMOUNT_EUR lacks Calc_
    assert not any("parameter without prefix" in m for m in hints)               # P_FromDate is fine


def test_package_overrides_profile():
    r = build([TEXT_SPEC], package={"profile": NAMING_PROFILE, "solution": "OTHER", "naming": {"exposed_suffix": "_X"}})
    assert r.naming.solution == "OTHER" and r.naming.exposed_suffix == "_X" and r.naming.param_prefix == "P_"


def test_profile_search_and_listing():
    assert profiles.split_ref("name:SOL") == ("name", "SOL") and profiles.split_ref("name") == ("name", None)
    assert profiles.split_ref("dir/p.yaml") == ("dir/p.yaml", None)
    found = {n for n, _, _ in profiles.list_profiles(EXAMPLES)}
    assert "example-naming" in found


def test_cli_build_validate_inspect_roundtrip_profile_flags():
    with tempfile.TemporaryDirectory() as d:
        rc, out, err = _run(["build", os.path.join(EXAMPLES, "05_naming_profile.yaml"), "-o", d])
        assert rc == 0, (out, err)
        assert "README_import_order.md" in os.listdir(d)
        assert "Import order" in open(os.path.join(d, "README_import_order.md"), encoding="utf-8").read()
        rc, out, _ = _run(["validate", d, "--profile", NAMING_PROFILE])
        assert rc == 0 and "0 errors" in out, out
        rc, out, _ = _run(["inspect", os.path.join(d, "SalesOrders.json"), "--columns"])
        assert rc == 0 and "SalesOrders" in out
        rc, out, _ = _run(["roundtrip", d])
        assert rc == 0 and "DIFF" not in out
    with tempfile.TemporaryDirectory() as d:
        rc, _, _ = _run(["build", os.path.join(EXAMPLES, "05_naming_profile.yaml"), "-o", d, "--lang", "de"])
        assert rc == 0 and "Importreihenfolge `" in open(os.path.join(d, "README_Importreihenfolge.md"), encoding="utf-8").read()


def test_cli_errors_and_exit_codes():
    rc, _, err = _run(["build", "/nonexistent/spec.yaml", "-o", "/tmp/never"])
    assert rc == 2 and "ERROR" in err
    rc, _, err = _run(["validate", "/nonexistent.json"])
    assert rc == 2
    rc, out, _ = _run(["profiles", EXAMPLES])
    assert rc == 0 and "example-naming" in out
    assert rc == 0


def test_new_creates_buildable_skeleton():
    with tempfile.TemporaryDirectory() as d:
        proj = os.path.join(d, "acme")
        rc, out, err = _run(["new", proj, "--name", "Acme Corp", "--space", "ACME_SALES"])
        assert rc == 0, err
        for rel in ("README.md", "profiles/acme_corp.yaml", "sources/EXAMPLE_ORDERS.csn.json", "specs/01_first_view.yaml", "specs/_spaces.yaml"):
            assert os.path.isfile(os.path.join(proj, rel)), rel
        res = spec.build_file(os.path.join(proj, "specs", "01_first_view.yaml"))
        assert res.package.views[0].name == "AcmeCorpOrders" and res.naming.enabled is False
        o = os.path.join(proj, "out")
        rc, out, err = _run(["build", os.path.join(proj, "specs", "01_first_view.yaml"), "-o", o, "--strict"])
        assert rc == 0, (out, err)               # no errors AND no warnings out of the box
        rc, out, _ = _run(["validate", o])
        assert rc == 0
        # never overwrite silently
        rc, _, err = _run(["new", proj, "--name", "Acme Corp"])
        assert rc == 2 and "exists" in err
        rc, _, _ = _run(["new", proj, "--name", "Acme Corp", "--force"])
        assert rc == 0
        csn = json.load(open(os.path.join(o, "AcmeCorpOrders.json")))
        assert "editorSettings" in csn and "AcmeCorpOrders" in csn["definitions"]


def test_new_output_is_deterministic():
    with tempfile.TemporaryDirectory() as d:
        outs = []
        for k in range(2):
            proj = os.path.join(d, f"p{k}")
            _run(["new", proj, "--name", "Same"])
            res = spec.build_file(os.path.join(proj, "specs", "01_first_view.yaml"))
            outs.append(json.dumps(emitter.emit_package(res.package), sort_keys=True))
        assert outs[0] == outs[1]


def test_build_refuses_path_escape_and_silent_overwrite():
    res = build([dict(TEXT_SPEC, view="../escaped")])
    with tempfile.TemporaryDirectory() as d:
        pf.raises(ValueError, "file name", lambda: cli.write_package(res, os.path.join(d, "out"), "pkg"))
        assert not os.path.exists(os.path.join(d, "escaped.json"))
        spec_path = os.path.join(d, "s.json")
        json.dump({"package": {"name": "P", "catalog": [os.path.join(EXAMPLES, "sources", "*.csn.json")]},
                   "views": [{"view": "V1", "usage": "relational", "sources": {"o": {"object": "SALES_ORDERS"}},
                              "pipeline": [{"id": "p", "op": "project", "from": "o", "keep": ["ORDER_ID"]}], "output": {"from": "p"}}]}, open(spec_path, "w"))
        out = os.path.join(d, "out")
        assert _run(["build", spec_path, "-o", out])[0] == 0
        assert _run(["build", spec_path, "-o", out])[0] == 0                # identical content: fine
        with open(os.path.join(out, "V1.json"), "w") as f:
            f.write("{}")                                                    # someone's file in the way
        rc, _, err = _run(["build", spec_path, "-o", out])
        assert rc == 2 and "--overwrite" in err and open(os.path.join(out, "V1.json")).read() == "{}"
        assert _run(["build", spec_path, "-o", out, "--overwrite"])[0] == 0


def test_invalid_enums_and_yaml_are_spec_errors():
    from helpers import FACT_SPEC
    def with_step(i, **kw):
        pipe = [dict(s) for s in FACT_SPEC["pipeline"]]
        pipe[i].update(kw)
        return dict(FACT_SPEC, pipeline=pipe)
    pf.raises(spec.SpecError, "join type", lambda: build([with_step(2, type="banana")]))
    pf.raises(spec.SpecError, "aggregation function", lambda: build([with_step(5, measures={"AMOUNT": "MEDIANISH"})]))
    r = build([with_step(5, measures={"AMOUNT": "AVG"})])
    assert any("untested" in w for w in r.package.views[0].warnings)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "bad.yaml")
        open(p, "w").write("package: {name: [unclosed\n")
        pf.raises(spec.SpecError, "invalid YAML", lambda: spec.load_spec(p))
        rc, _, err = _run(["build", p, "-o", os.path.join(d, "o")])
        assert rc == 2 and "invalid YAML" in err


def test_new_survives_hostile_names():
    with tempfile.TemporaryDirectory() as d:
        proj = os.path.join(d, "p")
        rc, _, err = _run(["new", proj, "--name", "Acme: East # \"x\"", "--profile", "../../escaped"])
        assert rc == 0, err
        assert not os.path.exists(os.path.join(d, "escaped.yaml")) and os.path.isdir(os.path.join(proj, "profiles"))
        rc, out, err = _run(["build", os.path.join(proj, "specs", "01_first_view.yaml"), "-o", os.path.join(proj, "out"), "--strict"])
        assert rc == 0, (out, err)


def test_more_input_validation():
    from helpers import FACT_SPEC
    pipe = [dict(s) for s in FACT_SPEC["pipeline"]]
    pipe[2] = dict(pipe[2], cardinality="x:y")
    pf.raises(spec.SpecError, "cardinality", lambda: build([dict(FACT_SPEC, pipeline=pipe)]))
    pipe[2] = dict(pipe[2], cardinality="1:1")
    assert any("untested" in w for w in build([dict(FACT_SPEC, pipeline=pipe)]).package.views[0].warnings)
    out = dict(FACT_SPEC["output"], columns={"AMOUNT": {"measure": "MEDIAN"}})
    pf.raises(spec.SpecError, "aggregation function", lambda: build([dict(FACT_SPEC, output=out)]))
    pf.raises(spec.SpecError, "duplicate view names", lambda: build([FACT_SPEC, FACT_SPEC]))
    pf.raises(spec.SpecError, "list of mappings", lambda: spec.build_spec({"views": "bad"}))
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "s.json")
        json.dump({"package": {}, "views": [{"view": "V", "pipeline": ["notamapping"]}]}, open(p, "w"))
        rc, _, err = _run(["build", p, "-o", os.path.join(d, "o")])
        assert rc == 2 and "ERROR" in err                                   # no traceback, exit 2


def test_output_file_collisions_are_errors():
    res = build([dict(TEXT_SPEC, view="P_ALL")], package={"name": "P"})
    with tempfile.TemporaryDirectory() as d:
        pf.raises(ValueError, "same file", lambda: cli.write_package(res, d, "P"))
        assert os.listdir(d) == []
