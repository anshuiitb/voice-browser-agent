"""What a Blender script may do. Blender itself isn't needed, and your clipboard isn't touched."""
import json

import pytest

import blender
from blender import check, deletes


@pytest.mark.parametrize("code", [
    "import bpy\nbpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 1))",
    "import bpy, math\nfrom mathutils import Vector\nm = bpy.data.materials.new('Red')\nm.use_nodes = True\n"
    "m.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (1, 0, 0, 1)\nbpy.context.object.rotation_euler.x = math.pi",
    "for _ in range(3): print(f'{_:.2f}')"])
def test_modelling_is_allowed(code):
    assert check(code) == ""


@pytest.mark.parametrize("code", [
    "import os", "import subprocess as s", "from sys import path", "from os.path import join", "open('x')", "eval('1')", "exec('1')",
    "__import__('os')", "().__class__", "getattr(bpy, 'x').__dict__", "bpy.ops.wm.quit_blender()", "o = bpy.ops\no.wm.save_mainfile()",
    "bpy.ops.wm.url_open(url='http://x')", "bpy.data.libraries.load('x')", "bpy.context.preferences", "bpy.app.timers.register(f)",
    "bpy.data.texts.new('x').as_module()", "ob.driver_add('location').driver.expression = 'x'", "scene.render.filepath = 'C:/x'",
    "bpy.data.images[0].save()", "bpy.utils.register_class(X)", "bpy.context.path_resolve('window_manager')", "'{0.x}'.format(bpy)",
    "from bpy import app", "from bpy import ops as o, utils", "import bpy.utils", "from random import _os", "def f(:", "bpy.ops.script.reload()"])
def test_everything_else_is_refused(code):
    # Names such as eval are not in the script's builtins, so those stop when it runs.
    if code.split("(")[0] in ("open", "eval", "exec"):
        assert code.split("(")[0] not in blender.BUILTINS
    else:
        assert check(code)


def test_knows_when_a_script_deletes_your_things():
    assert deletes("bpy.ops.object.delete()") and deletes("bpy.data.objects.remove(o, do_unlink=True)")
    assert not deletes("nodes.remove(n)\nparts.remove(1)\nbpy.ops.mesh.delete(type='FACE')")


def test_the_script_and_its_result(tmp_path, monkeypatch):
    monkeypatch.setattr(blender, "FOLDER", tmp_path / "x")
    line, answer = blender.prepare("print('it\\'s \"fine\"')\n")
    assert "\n" not in line and blender.read(answer) is None
    compile((tmp_path / "x" / "script.py").read_text(encoding="utf-8"), "script", "exec")
    answer.write_text(json.dumps({"made": ["Head"], "gone": ["Cube"]}))
    said = blender.summary(blender.read(answer))
    assert "Head" in said and "Cube" in said and "Ctrl+Z" in said
