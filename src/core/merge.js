import * as THREE from 'three';

const _color = new THREE.Color();

// Bake a solid colour into a geometry's vertex colours (converted to the
// renderer's linear working space) so several differently-coloured parts can
// share one material and one draw call.
export function colorize(geometry, color, matrix = null) {
  const g = geometry.index ? geometry.toNonIndexed() : geometry.clone();
  if (matrix) g.applyMatrix4(matrix);
  const count = g.attributes.position.count;
  const colors = new Float32Array(count * 3);
  _color.set(color);
  for (let i = 0; i < count; i++) {
    colors[i * 3] = _color.r;
    colors[i * 3 + 1] = _color.g;
    colors[i * 3 + 2] = _color.b;
  }
  g.setAttribute('color', new THREE.BufferAttribute(colors, 3));
  return g;
}

// Merge parts ({ geometry, color, matrix? }) into one non-indexed geometry.
// Takes ownership of the part geometries, which are disposable build-time objects.
export function mergeParts(parts) {
  const prepared = parts.map((p) => {
    const g = colorize(p.geometry, p.color ?? 0xffffff, p.matrix);
    p.geometry.dispose();
    return g;
  });
  let total = 0;
  let hasUv = true;
  for (const g of prepared) {
    total += g.attributes.position.count;
    if (!g.attributes.uv) hasUv = false;
  }
  const positions = new Float32Array(total * 3);
  const normals = new Float32Array(total * 3);
  const colors = new Float32Array(total * 3);
  const uvs = hasUv ? new Float32Array(total * 2) : null;
  let offset = 0;
  for (const g of prepared) {
    const n = g.attributes.position.count;
    positions.set(g.attributes.position.array, offset * 3);
    normals.set(g.attributes.normal.array, offset * 3);
    colors.set(g.attributes.color.array, offset * 3);
    if (uvs) uvs.set(g.attributes.uv.array, offset * 2);
    offset += n;
  }
  for (const g of prepared) g.dispose();

  const out = new THREE.BufferGeometry();
  out.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  out.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
  out.setAttribute('color', new THREE.BufferAttribute(colors, 3));
  if (uvs) out.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
  out.computeBoundingSphere();
  return out;
}

// Convenience: box part with optional Euler rotation and translation.
export function boxPart(w, h, d, x, y, z, color, rotX = 0, rotY = 0, rotZ = 0) {
  const geometry = new THREE.BoxGeometry(w, h, d);
  const matrix = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(rotX, rotY, rotZ));
  matrix.setPosition(x, y, z);
  return { geometry, color, matrix };
}
