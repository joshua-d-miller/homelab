# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   addons.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Loads your own additions: Python files in local/. They stay
#              with you, and an update of the page never touches them. Kellex
#              is one that comes with the page. Your own local/kellex.py goes
#              before it.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import importlib.util, json, os, pathlib, sys, traceback

ROOT = pathlib.Path(os.environ.get("LAB_ROOT") or pathlib.Path(__file__).resolve().parent.parent)
problems = {}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | load | ###
### -------- ###
# Loads Kellex and every Python file in local/, except its tests. One that
# does not load is noted in `problems`, and the page carries on without it.
def load():
    found = []
    files = [pathlib.Path(__file__).with_name("kellex.py"), *sorted((ROOT / "local").glob("*.py"))]
    for path in {p.name: p for p in files}.values():
        if path.name.startswith("test_"):
            continue
        spec = importlib.util.spec_from_file_location(f"local_{path.stem}", path)
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception as e:  # one broken addition must not take the page down
            problems[path.name] = (
                f"{path.parent.name}/{path.name} could not be loaded ({type(e).__name__}: {e})"
            )
            traceback.print_exc()
            continue
        sys.modules[spec.name] = module
        found.append(module)
    return found

MODULES = load()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | every | ###
### --------- ###
# Everything the additions list under one name (such as JOBS), one after
# another.
def every(name):
    return [x for m in MODULES for x in getattr(m, name, ())]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | merged | ###
### ---------- ###
# Everything the additions keep under one name, as a single dict.
def merged(name):
    return {k: v for m in MODULES for k, v in getattr(m, name, {}).items()}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | part | ###
### -------- ###
# What an addition shows in a part of Home, or None.
def part(name, *args):
    show = merged("PARTS").get(name)
    return show(*args) if show else None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | recipes | ###
### ----------- ###
# The rebuild recipes in local/recipes.json, if there are any.
def recipes(root):
    file = root / "local/recipes.json"
    return json.loads(file.read_text()) if file.exists() else {}
