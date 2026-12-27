"""Your own additions: Python files in mine/. They stay with you, and an update never touches them.

A file may define any of these:
  JOBS       jobkit.Job, shown with the page's own
  JOB_ICONS  {job id: icon}
  COMMON     job ids to also show on Home
  LOGINS     more questions for "lab setup": (name, label, shortest length)
  PARTS      {part of Home, such as "minecraft": function(settings, secrets, facts)}. None leaves it to the page
  UPDATES    (id, name, job id, {values}, function(ctx)) for Versions and updates
mine/recipes.json and mine/NAME.sh add recipes to "Rebuild from git". mine/install.sh runs on the Proxmox host after the installer.
"""
import importlib.util, json, os, pathlib, sys, traceback

ROOT = pathlib.Path(os.environ.get("LAB_ROOT") or pathlib.Path(__file__).resolve().parent.parent)
problems = {}


def load():
    found = []
    for path in sorted((ROOT / "mine").glob("*.py")):
        if path.name.startswith("test_"):
            continue
        spec = importlib.util.spec_from_file_location(f"mine_{path.stem}", path)
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception as e:  # one broken addition must not take the page down
            problems[path.name] = f"mine/{path.name} could not be loaded ({type(e).__name__}: {e})"
            traceback.print_exc()
            continue
        sys.modules[spec.name] = module
        found.append(module)
    return found


MODULES = load()


def every(name):
    return [x for m in MODULES for x in getattr(m, name, ())]


def merged(name):
    return {k: v for m in MODULES for k, v in getattr(m, name, {}).items()}


def part(name, *args):
    """What an addition shows in a part of Home, or None."""
    show = merged("PARTS").get(name)
    return show(*args) if show else None


def recipes(root):
    file = root / "mine/recipes.json"
    return json.loads(file.read_text()) if file.exists() else {}
