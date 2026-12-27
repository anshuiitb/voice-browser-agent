"""Runs short modelling scripts inside the Blender window that is open.

Building something by clicking takes hundreds of steps. A script does it in one, and Ctrl+Z undoes it.
The script comes from a model that also reads your screen, so it may only model: check() refuses anything
that reaches files, the internet, Blender's settings or other programs, and it runs without Python's own tools.
"""
import ast
import json
import tempfile
from pathlib import Path

MODULES = ("bpy", "math", "random", "mathutils", "bmesh")
BUILTINS = ("abs all any bool dict divmod enumerate filter float frozenset int isinstance len list map max min pow print range "
            "reversed round set sorted str sum tuple zip True False None Exception ValueError TypeError KeyError IndexError "
            "RuntimeError AttributeError ZeroDivisionError").split()
# Parts of Blender that open or save files, run other code, or change the program itself.
OFF_LIMITS = set(
    "wm script scripts text texts preferences window_manager window_managers app utils types handlers timers as_module as_string driver_add "
    "drivers driver expression libraries load load_from_file write save save_as save_render save_userpref filepath filepath_raw "
    "directory export_scene import_scene export_mesh import_mesh export_anim import_anim extensions file sound open console screen "
    "workspace workspaces sequencer cachefile cache_files ptcache fluid outliner path path_resolve path_from_id bl_rna rna_type "
    "keyconfigs addons msgbus gpu ctypes os sys subprocess pack unpack reload user_remap".split())
FOLDER = Path(tempfile.gettempdir(), "voice-agent-blender")


def check(code: str) -> str:
    """Why this script can't be run. Empty if it's fine."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError) as e:
        return f"the script isn't valid Python: {e}"
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or "."]
            wrong = next((n for n in names if n.split(".")[0] not in MODULES), None)
            hidden = [a.name for a in node.names if a.name.startswith("_") or a.name.split(".")[-1] in OFF_LIMITS]
            if wrong or hidden:
                return f"it can't import {wrong or hidden[0]}"
        name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""
        if name.startswith("_") and name != "_" or isinstance(node, ast.Attribute) and (name in OFF_LIMITS or name.startswith("format")):
            return f"it can't use {name!r}"
    return ""


def deletes(code: str) -> bool:
    """Does it delete things from the scene, rather than parts of something it is making?"""
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            whole = ast.unparse(node.func)
            if node.func.attr in ("batch_remove", "orphans_purge") or whole.endswith("object.delete") or (
                    node.func.attr == "remove" and "data." in whole):
                return True
    return False


RUNNER = '''
import bpy, json, traceback
def _go():
    allowed, names, area = %(modules)r, %(builtins)r, bpy.context.area
    def importer(name, *rest):
        if name.split(".")[0] not in allowed:
            raise ImportError(name)
        return __import__(name, *rest)
    tools = {n: __builtins__[n] if isinstance(__builtins__, dict) else getattr(__builtins__, n) for n in names}
    before, result = {o.name for o in bpy.data.objects}, {}
    try:
        if bpy.context.object and bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        exec(compile(%(code)r, "script", "exec"), {"__builtins__": {**tools, "__import__": importer}, "__name__": "script", "bpy": bpy})
        if bpy.context.object and bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
    except BaseException as e:
        lines = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == "script"]
        result["error"] = f"line {lines[-1] if lines else '?'}: {type(e).__name__}: {e}"[:400]
        for o in [o for o in bpy.data.objects if o.name not in before]:  # don't leave half of it behind
            bpy.data.objects.remove(o)
    now = {o.name for o in bpy.data.objects}
    result["made"], result["gone"] = sorted(now - before), sorted(before - now)
    def tidy():
        # Not straight away: Blender crashes if a console disappears while it is running something.
        try:
            for window in bpy.context.window_manager.windows:
                for a in window.screen.areas:
                    if area and a == area:
                        a.type = "VIEW_3D"
                        region = next(r for r in a.regions if r.type == "WINDOW")
                        for o in bpy.context.view_layer.objects:
                            o.select_set(o.name in result["made"])
                        with bpy.context.temp_override(window=window, area=a, region=region):
                            bpy.ops.view3d.view_selected() if result["made"] else bpy.ops.view3d.view_all()
        finally:
            with open(%(answer)r, "w", encoding="utf-8") as f:
                json.dump(result, f)
    tidy() if bpy.app.background else bpy.app.timers.register(tidy, first_interval=0.2)
_go()
'''


def prepare(code: str) -> tuple[str, Path]:
    """The one line to run in Blender's Python console, and the file its result will be in."""
    FOLDER.mkdir(exist_ok=True)
    script, answer = FOLDER / "script.py", FOLDER / "result.json"
    answer.unlink(missing_ok=True)
    script.write_text(RUNNER % {"modules": MODULES, "builtins": BUILTINS, "code": code, "answer": str(answer)}, encoding="utf-8")
    return f"exec(compile(open({str(script)!r}, encoding='utf-8').read(), 'agent', 'exec'))", answer


def read(answer: Path) -> dict | None:
    try:
        return json.loads(answer.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # not there yet, or half written
        return None


def summary(result: dict) -> str:
    made, gone = result["made"], result["gone"]
    text = f"It added {len(made)} objects: {', '.join(made[:25])}" if made else "It added no new objects"
    return text + (f". These are gone from the scene: {', '.join(gone[:10])}. Tell the user Ctrl+Z brings them back" if gone else "")
