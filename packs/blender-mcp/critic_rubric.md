# Target 40 Critic Rubric: Blender MCP Scar Pack

Apply this original MIT rubric alongside Makeflow's Six Pillars Adversarial Review whenever `blender-mcp` is active.

## Blender Python (`bpy`) and MCP Verification Checklist

1. **Direct Data API Discipline**: Confirm batch mesh and object creation uses `bpy.data` and `bmesh` directly rather than UI-bound `bpy.ops` loops (`SCAR-PACK-BLENDER-0001`).
2. **Datablock Reference and Thread Safety**: Confirm scripts re-resolve `StructRNA` handles by name after mode changes or reloads, and marshal background socket work via `bpy.app.timers` (`SCAR-PACK-BLENDER-0002`, `SCAR-PACK-BLENDER-0003`).
3. **Version-Scoped Blender 4.x/5.x Parity**: Reject removed `use_auto_smooth` calls, unverified `Principled BSDF` socket indices, or unguarded EEVEE and Grease Pencil v3 identifiers (`SCAR-PACK-BLENDER-0006` through `SCAR-PACK-BLENDER-0008`).
4. **3D Geometry and Asset Pipeline Hygiene**: Verify radians (`math.radians`), uniform applied scale before modifiers/UVs, consistent outward normals, welded vertices, non-destructive modifiers, and packed or relative textures (`SCAR-PACK-BLENDER-0005`, `SCAR-PACK-BLENDER-0009` through `SCAR-PACK-BLENDER-0012`).
5. **MCP Checkpointing and Visual Verification (`#383`)**: Confirm `.blend` checkpointing (`copy=True`) before mutating runs, bounded scene queries, and multi-angle viewport screenshot inspection via `read_file` (`SCAR-PACK-BLENDER-0013`, `SCAR-PACK-BLENDER-0014`).
