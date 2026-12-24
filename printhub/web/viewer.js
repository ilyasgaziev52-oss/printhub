// 3D-просмотр модели на столе принтера (three.js)
import * as THREE from 'three';
import { STLLoader } from './vendor/STLLoader.js';
import { OrbitControls } from './vendor/OrbitControls.js';

export class ModelViewer {
  constructor(container) {
    this.container = container;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(40, 4 / 3, 0.1, 10000);
    this.camera.up.set(0, 0, 1);
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    container.appendChild(this.renderer.domElement);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.addEventListener('start', () => { this._to = null; });     // взялись за мышь — полёт прерывается

    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x8899aa, 1.6));
    const dir = new THREE.DirectionalLight(0xffffff, 1.6);
    dir.position.set(1, -1.5, 2);
    this.scene.add(dir);
    this.bedGroup = new THREE.Group();
    this.scene.add(this.bedGroup);
    this.mesh = null;
    this.overhangMesh = null;
    this.marks = new THREE.Group();          // места, на которые указывает проверка модели
    this.scene.add(this.marks);
    this.offset = new THREE.Vector3();
    this.bed = [220, 220, 250];
    this.setBed(this.bed);

    this._resize = () => this.resize();
    new ResizeObserver(this._resize).observe(container);
    this.resize();
    const loop = () => {
      this._raf = requestAnimationFrame(loop);
      this._fly();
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

  setBed(size) {
    const [x, y, z] = size.map((v) => (v && v > 0 ? v : 220));
    this.bed = [x, y, z];
    this.bedGroup.clear();
    const plate = new THREE.Mesh(
      new THREE.PlaneGeometry(x, y),
      new THREE.MeshStandardMaterial({ color: 0x808a96, transparent: true, opacity: 0.25, side: THREE.DoubleSide }));
    plate.position.set(x / 2, y / 2, -0.01);
    this.bedGroup.add(plate);
    const grid = new THREE.GridHelper(Math.max(x, y), Math.round(Math.max(x, y) / 10), 0x667085, 0x98a2b3);
    grid.rotation.x = Math.PI / 2;
    grid.position.set(x / 2, y / 2, 0);
    grid.material.opacity = 0.35;
    grid.material.transparent = true;
    this.bedGroup.add(grid);
    const box = new THREE.Box3Helper(new THREE.Box3(new THREE.Vector3(0, 0, 0), new THREE.Vector3(x, y, z)), 0x5b8cff);
    box.material.opacity = 0.3;
    box.material.transparent = true;
    this.bedGroup.add(box);
  }

  async loadUrl(url, { overhangAngle = 45 } = {}) {
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(await resp.text());
    const buf = await resp.arrayBuffer();
    const geom = new STLLoader().parse(buf);
    this.show(geom, overhangAngle);
  }

  show(geom, overhangAngle = 45) {
    if (this.mesh) { this.scene.remove(this.mesh); this.mesh.geometry.dispose(); }
    if (this.overhangMesh) { this.scene.remove(this.overhangMesh); this.overhangMesh.geometry.dispose(); }
    geom.computeBoundingBox();
    const bb = geom.boundingBox;
    // кладём на стол и ставим в центр
    const cx = (bb.min.x + bb.max.x) / 2, cy = (bb.min.y + bb.max.y) / 2;
    this.offset.set(this.bed[0] / 2 - cx, this.bed[1] / 2 - cy, -bb.min.z);
    geom.translate(this.offset.x, this.offset.y, this.offset.z);
    geom.computeVertexNormals();
    const mat = new THREE.MeshStandardMaterial({ color: 0x4f86f7, metalness: 0.05, roughness: 0.6, flatShading: false });
    this.mesh = new THREE.Mesh(geom, mat);
    this.scene.add(this.mesh);

    // подсветка нависаний
    const pos = geom.getAttribute('position');
    const thr = -Math.sin(overhangAngle * Math.PI / 180);
    const tmpA = new THREE.Vector3(), tmpB = new THREE.Vector3(), tmpC = new THREE.Vector3(), n = new THREE.Vector3();
    const over = [];
    for (let i = 0; i < pos.count; i += 3) {
      tmpA.fromBufferAttribute(pos, i); tmpB.fromBufferAttribute(pos, i + 1); tmpC.fromBufferAttribute(pos, i + 2);
      n.subVectors(tmpC, tmpB).cross(tmpA.clone().sub(tmpB)).normalize();
      const minZ = Math.min(tmpA.z, tmpB.z, tmpC.z);
      if (n.z < thr && minZ > 0.2) {
        over.push(tmpA.x, tmpA.y, tmpA.z, tmpB.x, tmpB.y, tmpB.z, tmpC.x, tmpC.y, tmpC.z);
      }
    }
    if (over.length) {
      const g2 = new THREE.BufferGeometry();
      g2.setAttribute('position', new THREE.Float32BufferAttribute(over, 3));
      g2.computeVertexNormals();
      this.overhangMesh = new THREE.Mesh(g2, new THREE.MeshStandardMaterial({
        color: 0xe5484d, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1 }));
      this.scene.add(this.overhangMesh);
    }
    this.fit();
  }

  /** Отметить места: [{pos: [x, y, z] в координатах модели, size, severity}]. */
  setMarks(list) {
    this.marks.clear();
    const box = new THREE.Box3().setFromObject(this.mesh || this.bedGroup);
    const r = Math.max(box.getSize(new THREE.Vector3()).length() * 0.012, 0.6);
    list.forEach((f, i) => {
      if (!f.pos) return;
      const color = { error: 0xff3b30, warning: 0xff9500, info: 0x34c759 }[f.severity] || 0xff9500;
      const m = new THREE.Mesh(new THREE.SphereGeometry(r, 20, 14),
        new THREE.MeshBasicMaterial({ color, depthTest: false, transparent: true, opacity: 0.9 }));
      m.position.set(...f.pos).add(this.offset);
      m.renderOrder = 5;
      m.userData = { i, size: f.size || 5 };
      this.marks.add(m);
    });
  }

  /** Подлететь к отметке номер i. */
  focusMark(i) {
    const m = this.marks.children.find((x) => x.userData.i === i);
    if (!m) return;
    this.marks.children.forEach((x) => x.scale.setScalar(x === m ? 1.6 : 1));
    const box = new THREE.Box3().setFromObject(this.mesh);
    const c = box.getCenter(new THREE.Vector3());
    const out = new THREE.Vector3(m.position.x - c.x, m.position.y - c.y, 0);
    if (out.length() < 1) out.set(0.6, -1, 0);
    // снаружи и немного снизу: нависания видно именно оттуда
    out.normalize().setZ(-0.25).normalize();
    const dist = Math.max(m.userData.size * 4, box.getSize(new THREE.Vector3()).length() * 0.55, 15);
    this._to = { pos: m.position.clone().addScaledVector(out, dist), target: m.position.clone() };
  }

  _fly() {
    if (!this._to) return;
    this.camera.position.lerp(this._to.pos, 0.14);
    this.controls.target.lerp(this._to.target, 0.14);
    if (this.camera.position.distanceTo(this._to.pos) < 0.3) this._to = null;
  }

  setOverhangsVisible(v) { if (this.overhangMesh) this.overhangMesh.visible = v; }

  fit() {
    const box = new THREE.Box3().setFromObject(this.mesh || this.bedGroup);
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(size.x, size.y, size.z, 20);
    this.controls.target.copy(center);
    this.camera.position.set(center.x + radius * 1.4, center.y - radius * 1.8, center.z + radius * 1.2);
    this.camera.near = radius / 100;
    this.camera.far = radius * 100;
    this.camera.updateProjectionMatrix();
  }

  snapshot(size = 256) {
    this.renderer.render(this.scene, this.camera);
    const src = this.renderer.domElement;
    const c = document.createElement('canvas');
    c.width = size; c.height = size;
    const ctx = c.getContext('2d');
    const s = Math.min(src.width, src.height);
    ctx.drawImage(src, (src.width - s) / 2, (src.height - s) / 2, s, s, 0, 0, size, size);
    return c.toDataURL('image/png');
  }

  dispose() {
    cancelAnimationFrame(this._raf);
    this.renderer.dispose();
    this.container.innerHTML = '';
  }
}

// ------------------------------------------------------------------ превью для каталога
let thumbRenderer = null;
/** Рисует превью 3D-модели (STL по ссылке) в фирменных цветах: модель в изометрии на прозрачном фоне. */
export async function renderThumbnail(url, w = 400, h = 300) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(await resp.text());
  const geom = new STLLoader().parse(await resp.arrayBuffer());
  geom.computeVertexNormals();
  geom.computeBoundingBox();
  const bb = geom.boundingBox;
  geom.translate(-(bb.min.x + bb.max.x) / 2, -(bb.min.y + bb.max.y) / 2, -bb.min.z);
  if (!thumbRenderer) {
    thumbRenderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    thumbRenderer.setPixelRatio(1);
  }
  thumbRenderer.setSize(w, h, false);
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x6b7b8c, 1.8));
  const dir = new THREE.DirectionalLight(0xffffff, 1.7);
  dir.position.set(1, -1.6, 2.2);
  scene.add(dir);
  const mesh = new THREE.Mesh(geom, new THREE.MeshStandardMaterial({ color: 0x19b4c4, metalness: 0.05, roughness: 0.55 }));
  scene.add(mesh);
  const box = new THREE.Box3().setFromObject(mesh);
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const r = Math.max(size.length() / 2, 1);
  const cam = new THREE.PerspectiveCamera(32, w / h, r / 100, r * 100);
  cam.up.set(0, 0, 1);
  const d = r / Math.sin((32 * Math.PI / 180) / 2) * 1.05;
  const v = new THREE.Vector3(0.62, -0.95, 0.62).normalize();
  cam.position.copy(center).addScaledVector(v, d);
  cam.lookAt(center);
  thumbRenderer.render(scene, cam);
  const data = thumbRenderer.domElement.toDataURL('image/png');
  geom.dispose(); mesh.material.dispose();
  return data;
}
