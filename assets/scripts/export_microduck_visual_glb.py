"""Export the repository's MuJoCo visual meshes as one browser-ready GLB.

The simulator already uses the CAD meshes from microduck_rl. This exporter keeps
the same mesh orientation, colours, and STAND pose for the Studio viewport.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import mujoco
import numpy as np


ROOT = Path(__file__).resolve().parents[2]
SCENE = ROOT / "microduck_rl/src/mjlab_microduck/robot/microduck/scene_backlash.xml"
OUT = ROOT / "microduck_studio/frontend/public/assets/studio_3d/microduck_visual.glb"


def pad4(value: bytes, fill: bytes = b"\x00") -> bytes:
    return value + fill * ((4 - len(value) % 4) % 4)


def transform_from_mujoco(pos: np.ndarray, mat: np.ndarray) -> np.ndarray:
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = np.asarray(mat, dtype=np.float64).reshape(3, 3)
    matrix[:3, 3] = np.asarray(pos, dtype=np.float64)
    return matrix


def mat4_to_gltf(matrix: np.ndarray) -> list[float]:
    # glTF stores matrices in column-major order.
    return np.asarray(matrix, dtype=np.float32).reshape(-1, order="F").tolist()


def export() -> Path:
    model = mujoco.MjModel.from_xml_path(str(SCENE))
    data = mujoco.MjData(model)
    stand = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_KEY, "STAND")
    mujoco.mj_resetDataKeyframe(model, data, stand)
    mujoco.mj_forward(model, data)

    blob = bytearray()
    buffer_views: list[dict] = []
    accessors: list[dict] = []

    def append_array(array: np.ndarray, component_type: int, target: int, *, count: int, typ: str, minmax: bool = False) -> int:
        raw = np.asarray(array).tobytes(order="C")
        offset = len(blob)
        blob.extend(raw)
        blob.extend(b"\x00" * ((4 - len(blob) % 4) % 4))
        view_index = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(raw), "target": target})
        accessor = {"bufferView": view_index, "componentType": component_type, "count": count, "type": typ}
        if minmax:
            values = np.asarray(array)
            accessor["min"] = values.min(axis=0).astype(float).tolist()
            accessor["max"] = values.max(axis=0).astype(float).tolist()
        accessors.append(accessor)
        return len(accessors) - 1

    materials: list[dict] = []
    material_by_id: dict[int, int] = {}
    for mat_id in range(model.nmat):
        rgba = model.mat_rgba[mat_id].astype(float).tolist()
        material_by_id[mat_id] = len(materials)
        materials.append({
            "name": mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_MATERIAL, mat_id) or f"material_{mat_id}",
            "pbrMetallicRoughness": {
                "baseColorFactor": rgba,
                "metallicFactor": 0.18 if np.mean(rgba[:3]) < 0.45 else 0.03,
                "roughnessFactor": 0.5,
            },
            "doubleSided": True,
        })

    meshes: list[dict] = []
    mesh_by_pair: dict[tuple[int, int], int] = {}
    # Preserve the MuJoCo body hierarchy so the browser can animate the CAD
    # parts around the same joint pivots as the simulator.
    body_world: dict[int, np.ndarray] = {0: np.eye(4, dtype=np.float64)}
    for body_id in range(1, model.nbody):
        body_world[body_id] = transform_from_mujoco(data.xpos[body_id], data.xmat[body_id])
    nodes: list[dict] = []
    body_node: dict[int, int] = {}
    for body_id in range(1, model.nbody):
        parent_id = int(model.body_parentid[body_id])
        parent_world = body_world.get(parent_id, np.eye(4, dtype=np.float64))
        local = np.linalg.inv(parent_world) @ body_world[body_id]
        body_node[body_id] = len(nodes)
        nodes.append({
            "name": mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, body_id) or f"body_{body_id}",
            "matrix": mat4_to_gltf(local),
            "children": [],
        })
        if parent_id in body_node:
            nodes[body_node[parent_id]]["children"].append(body_node[body_id])
    for geom_id in range(model.ngeom):
        if int(model.geom_group[geom_id]) != 2 or int(model.geom_type[geom_id]) != int(mujoco.mjtGeom.mjGEOM_MESH):
            continue
        mesh_id = int(model.geom_dataid[geom_id])
        mat_id = int(model.geom_matid[geom_id])
        pair = (mesh_id, mat_id)
        if pair not in mesh_by_pair:
            va = int(model.mesh_vertadr[mesh_id])
            vn = int(model.mesh_vertnum[mesh_id])
            fa = int(model.mesh_faceadr[mesh_id])
            fn = int(model.mesh_facenum[mesh_id])
            vertices = np.asarray(model.mesh_vert[va : va + vn], dtype=np.float32)
            normals = np.asarray(model.mesh_normal[va : va + vn], dtype=np.float32)
            faces = np.asarray(model.mesh_face[fa : fa + fn], dtype=np.uint32).reshape(-1)
            pos_accessor = append_array(vertices, 5126, 34962, count=vn, typ="VEC3", minmax=True)
            norm_accessor = append_array(normals, 5126, 34962, count=vn, typ="VEC3")
            idx_accessor = append_array(faces, 5125, 34963, count=faces.size, typ="SCALAR")
            name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_MESH, mesh_id) or f"mesh_{mesh_id}"
            mesh_by_pair[pair] = len(meshes)
            meshes.append({
                "name": f"{name}_{mat_id}",
                "primitives": [{"attributes": {"POSITION": pos_accessor, "NORMAL": norm_accessor}, "indices": idx_accessor, "material": material_by_id[mat_id]}],
            })
        body_id = int(model.geom_bodyid[geom_id])
        geom_name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_GEOM, geom_id) or f"geom_{geom_id}"
        geom_world = transform_from_mujoco(data.geom_xpos[geom_id], data.geom_xmat[geom_id])
        local = np.linalg.inv(body_world[body_id]) @ geom_world
        geom_node = len(nodes)
        nodes.append({"name": geom_name, "mesh": mesh_by_pair[pair], "matrix": mat4_to_gltf(local)})
        nodes[body_node[body_id]]["children"].append(geom_node)

    asset = {"version": "2.0", "generator": "Microduck MuJoCo visual exporter"}
    gltf = {
        "asset": asset,
        "scene": 0,
        "scenes": [{"nodes": [body_node[1]]}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(blob)}],
    }
    json_bytes = pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    bin_bytes = pad4(bytes(blob))
    header = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(json_bytes) + 8 + len(bin_bytes))
    output = header + struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes + struct.pack("<I4s", len(bin_bytes), b"BIN\x00") + bin_bytes
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(output)
    print(f"wrote {OUT} ({len(output) / 1024 / 1024:.1f} MiB, {len(nodes)} visual nodes)")
    return OUT


if __name__ == "__main__":
    export()
