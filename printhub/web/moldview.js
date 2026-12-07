// 3D-просмотр формы для литья: отливка, детали формы на своих местах, плоскость шва, воронки.
// «Раздвинуть» разводит детали в стороны, куда они снимаются; клик по отливке ставит точку заливки.
import * as THREE from 'three';
import { STLLoader } from './vendor/STLLoader.js';
import { OrbitControls } from './vendor/OrbitControls.js';

const PART_COLORS = [0x3d7ecb, 0xd8ccb4, 0x74b350, 0xe0a33c, 0x9b7fd1, 0x4bb3a8, 0xd9707a];

export class MoldViewer {
  constructor(container) {
    this.container = container;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(38, 4 / 3, 0.1, 10000);
    this.camera.up.set(0, 0, 1);
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    container.appendChild(this.renderer.domElement);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x8899aa, 1.5));
    const dir = new THREE.DirectionalLight(0xffffff, 1.7);
    dir.position.set(1, -1.4, 2.2);
    this.scene.add(dir);
    const back = new THREE.DirectionalLight(0xffffff, 0.6);
    back.position.set(-1.2, 1.5, 0.6);
    this.scene.add(back);
    this.root = new THREE.Group();
    this.scene.add(this.root);
    this.parts = [];        // {mesh, pull: Vector3, role}
    this.cast = null;
    this.markers = new THREE.Group();
    this.plane = null;
    this.grid = null;
    this.explode = 0;
    this.moldVisible = true;
    this.onPick = null;
    this._token = 0;

    // клик (без перетаскивания) по отливке — точка заливки
    let down = null;
    const el = this.renderer.domElement;
    el.addEventListener('pointerdown', (e) => { down = [e.clientX, e.clientY]; });
    el.addEventListener('pointerup', (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4 || !this.onPick || !this.cast) return;
      const r = el.getBoundingClientRect();
      const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      const ray = new THREE.Raycaster();
      ray.setFromCamera(ndc, this.camera);
      const targets = [this.cast, ...(this.moldVisible ? this.parts.filter((p) => p.role === 'part').map((p) => p.mesh) : [])];
      const hit = ray.intersectObjects(targets, false)[0];
      if (hit && hit.object === this.cast) this.onPick(hit.point.clone().sub(this.cast.position));
    });

    this._resize = () => this.resize();
    this._ro = new ResizeObserver(this._resize);
    this._ro.observe(container);
    this.resize();
    const loop = () => {
      this._raf = requestAnimationFrame(loop);
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    };
    loop();
  }

  resize() {
    const w = this.container.clientWidth || 400;
    const h = this.container.clientHeight || 300;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  /** Показать результат предпросмотра: view — [{name, role: cast|part, pull, url}]. */
  async show(view, { castColor = '#efe4c8', seam = null, sprues = [], vents = [], keepCamera = false } = {}) {
    const token = ++this._token;
    const loader = new STLLoader();
    const geoms = await Promise.all(view.map(async (v) => {
      const r = await fetch(v.url);
      if (!r.ok) throw new Error(await r.text());
      return loader.parse(await r.arrayBuffer());
    }));
    if (token !== this._token) { geoms.forEach((g) => g.dispose()); return; }   // пока грузили — собрали новую
    this.clear();
    let k = 0;
    view.forEach((v, i) => {
      const g = geoms[i];
      g.computeVertexNormals();
      const isCast = v.role === 'cast';
      const mat = new THREE.MeshStandardMaterial({
        color: isCast ? new THREE.Color(castColor) : PART_COLORS[k++ % PART_COLORS.length],
        roughness: isCast ? 0.45 : 0.7, metalness: 0.02, side: THREE.DoubleSide,
        polygonOffset: !isCast, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
      const mesh = new THREE.Mesh(g, mat);
      mesh.userData.name = v.name;
      this.root.add(mesh);
      if (isCast) this.cast = mesh;
      else this.parts.push({ mesh, pull: new THREE.Vector3(...v.pull), role: v.role });
    });
    const box = new THREE.Box3().setFromObject(this.root);
    this.box = box;
    this.size = box.getSize(new THREE.Vector3());
    this._grid(box);
    this.setSeam(seam);
    this.setMarkers(sprues, vents);
    this.setExplode(this.explode);
    this.setMoldVisible(this.moldVisible);
    if (!keepCamera) this.fit();
  }

  clear() {
    for (const o of [...this.root.children]) {
      this.root.remove(o);
      if (o.geometry) o.geometry.dispose();
      if (o.material) o.material.dispose();
    }
    this.parts = [];
    this.cast = null;
  }

  _grid(box) {
    if (this.grid) this.scene.remove(this.grid);
    const s = Math.max(this.size.x, this.size.y) * 2.2 + 40;
    const grid = new THREE.GridHelper(s, Math.round(s / 10), 0x667085, 0x98a2b3);
    grid.rotation.x = Math.PI / 2;
    grid.position.set((box.min.x + box.max.x) / 2, (box.min.y + box.max.y) / 2, box.min.z - 0.05);
    grid.material.opacity = 0.3;
    grid.material.transparent = true;
    this.grid = grid;
    this.scene.add(grid);
  }

  /** Плоскость шва: {axis: x|y|z, at: координата}. */
  setSeam(seam) {
    if (this.plane) { this.scene.remove(this.plane); this.plane.geometry.dispose(); this.plane.material.dispose(); this.plane = null; }
    if (!seam || !this.box) return;
    const b = this.box, pad = 6;
    const sx = b.max.x - b.min.x + pad, sy = b.max.y - b.min.y + pad, sz = b.max.z - b.min.z + pad;
    const c = b.getCenter(new THREE.Vector3());
    const [w, h] = seam.axis === 'x' ? [sy, sz] : seam.axis === 'y' ? [sx, sz] : [sx, sy];
    const geo = new THREE.PlaneGeometry(w, h);
    const mat = new THREE.MeshBasicMaterial({ color: 0x2f8cff, transparent: true, opacity: 0.22, side: THREE.DoubleSide, depthWrite: false });
    const p = new THREE.Mesh(geo, mat);
    if (seam.axis === 'x') { p.rotation.set(0, Math.PI / 2, 0); p.position.set(seam.at, c.y, c.z); }
    else if (seam.axis === 'y') { p.rotation.set(Math.PI / 2, 0, 0); p.position.set(c.x, seam.at, c.z); }
    else p.position.set(c.x, c.y, seam.at);
    p.renderOrder = 2;
    this.plane = p;
    this.scene.add(p);
  }

  /** Габарит отливки: {min: {x, y, z}, max: {x, y, z}}. */
  castBounds() {
    const b = new THREE.Box3().setFromObject(this.cast);
    return { min: b.min, max: b.max };
  }

  setSeamVisible(v) { if (this.plane) this.plane.visible = v; }

  /** Метки: воронки (оранжевые стрелки) и воздушники (голубые) над точками [x, y(, z)]. */
  setMarkers(sprues = [], vents = []) {
    this.scene.remove(this.markers);
    this.markers = new THREE.Group();
    const top = this.cast ? new THREE.Box3().setFromObject(this.cast).max.z : 0;
    const zAt = (x, y) => {
      if (!this.cast) return top;
      const ray = new THREE.Raycaster(new THREE.Vector3(x, y, top + 1000), new THREE.Vector3(0, 0, -1));
      const hit = ray.intersectObject(this.cast, false)[0];
      return hit ? hit.point.z : top;
    };
    const s = Math.max(4, (this.size ? Math.max(this.size.x, this.size.y) : 60) * 0.06);
    const add = (p, color, scale) => {
      const z = p.length > 2 ? p[2] : zAt(p[0], p[1]);
      const cone = new THREE.Mesh(new THREE.ConeGeometry(s * 0.45 * scale, s * scale, 24),
        new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 0.25 }));
      cone.rotation.x = -Math.PI / 2;       // остриём вниз, к точке
      cone.position.set(p[0], p[1], z + s * scale * 0.5 + 0.5);
      this.markers.add(cone);
    };
    sprues.forEach((p) => add(p, 0xf08c1a, 1));
    vents.forEach((p) => add(p, 0x2fa9e0, 0.6));
    this.scene.add(this.markers);
  }

  /** 0 — форма в сборе, 1 — детали разведены в стороны, куда снимаются. */
  setExplode(t) {
    this.explode = t;
    const d = (this.size ? Math.max(this.size.x, this.size.y, this.size.z) : 80) * 0.55;
    for (const p of this.parts) p.mesh.position.copy(p.pull).multiplyScalar(d * t);
  }

  /** Плавно раздвинуть / собрать. */
  animateExplode(to, ms = 450) {
    const from = this.explode, t0 = performance.now();
    const step = (now) => {
      const k = Math.min(1, (now - t0) / ms);
      this.setExplode(from + (to - from) * (1 - Math.pow(1 - k, 3)));
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  setMoldVisible(v) {
    this.moldVisible = v;
    for (const p of this.parts) if (p.role === 'part' && p.pull.lengthSq() > 0) p.mesh.visible = v;
  }

  fit() {
    const box = new THREE.Box3().setFromObject(this.root);
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(size.x, size.y, size.z, 20);
    this.controls.target.copy(center);
    this.camera.position.set(center.x + radius * 1.5, center.y - radius * 2.0, center.z + radius * 1.1);
    this.camera.near = radius / 100;
    this.camera.far = radius * 100;
    this.camera.updateProjectionMatrix();
  }

  snapshot(size = 256) {
    this.renderer.render(this.scene, this.camera);
    const src = this.renderer.domElement;
    const c = document.createElement('canvas');
    c.width = size; c.height = size;
    const s = Math.min(src.width, src.height);
    c.getContext('2d').drawImage(src, (src.width - s) / 2, (src.height - s) / 2, s, s, 0, 0, size, size);
    return c.toDataURL('image/png');
  }

  dispose() {
    cancelAnimationFrame(this._raf);
    this._ro.disconnect();
    this.clear();
    this.renderer.dispose();
    this.container.innerHTML = '';
  }
}
