"""Positive Semgrep fixture triggering Blender 4.1+ shading and bpy.ops loop rules."""


def build_cubes_bad(bpy, count: int) -> None:
  """Demonstrates UI-bound bpy.ops inside a loop and removed use_auto_smooth."""
  for idx in range(count):
    bpy.ops.mesh.primitive_cube_add(location=(idx * 2.0, 0.0, 0.0))

  mesh = bpy.data.meshes["Cube"]
  mesh.use_auto_smooth = True
