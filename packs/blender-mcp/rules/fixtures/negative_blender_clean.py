"""Negative Semgrep fixture demonstrating clean direct bpy.data and bmesh APIs."""


def build_meshes_clean(bpy, bmesh, count: int) -> None:
  """Creates meshes directly with bpy.data and bmesh without bpy.ops loops."""
  collection = bpy.context.scene.collection
  for idx in range(count):
    mesh = bpy.data.meshes.new(f"Panel_{idx}")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    obj = bpy.data.objects.new(f"Panel_{idx}", mesh)
    obj.location = (idx * 2.0, 0.0, 0.0)
    collection.objects.link(obj)
