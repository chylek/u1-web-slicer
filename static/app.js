import * as T from './vendor/three.module.min.js';
import {OrbitControls} from './vendor/OrbitControls.js';
import {TransformControls} from './vendor/TransformControls.js';

const $ = (id) => document.getElementById(id);
const WIDE = matchMedia('(min-width:900px) and (min-height:560px) and (pointer:fine)'); // same query as style.css
const el = (tag, cls, txt) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (txt != null) e.textContent = txt;
  return e;
};
const count = (n, what) => `${n} ${what}${n === 1 ? '' : 's'}`; // "1 object", "2 objects"
// names, colours and types come out of project files: they go in as text, never as innerHTML
const two = (e, txt, small) => e.replaceChildren(String(txt), el('small', '', small));
const swatch = (colour, txt) => {
  const s = el('span'),
    i = el('i');
  i.style.background = colour;
  s.append(i, txt);
  return s;
};

// ---------- icons (stroke, 24 grid)
const ICONS = {
  folder: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  chev: 'M6 9l6 6 6-6',
  save: 'M5 3h11l3 3v13a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM8 3v5h7V3M7 21v-7h10v7',
  plus: 'M12 5v14M5 12h14',
  grid: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  rl: 'M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5',
  rr: 'M21 12a9 9 0 1 1-3-6.7L21 8M21 3v5h-5',
  move: 'M12 2v20M2 12h20M9 5l3-3 3 3M9 19l3 3 3-3M5 9l-3 3 3 3M19 9l3 3-3 3',
  rot3: 'M20 13a8 8 0 1 1-2.3-5.7M20 4v5h-5M12 12l-7 7M12 12l8-4',
  lay: 'M3 20h18M7 4l10 3-4 9-10-3zM12 16v4',
  scale: 'M4 14v6h6M4 20l6-6M20 10V4h-6M20 4l-6 6M14 20h6v-6',
  dropb: 'M3 21h18M12 3v11M8 10l4 4 4-4M6 17h12',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1',
  split: 'M3 8h7v8H3zM14 8h7v8h-7zM12 4v16',
  trash: 'M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3',
  x: 'M6 6l12 12M18 6L6 18',
  cam: 'M3 8h4l2-3h6l2 3h4v11H3zM12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z',
  pin: 'M9 4h6l-1 6 3 3H7l3-3zM12 13v8',
  layers: 'M12 3l9 5-9 5-9-5zM3 13l9 5 9-5',
  printer: 'M6 9V3h12v6M6 18H4v-7h16v7h-2M8 14h8v7H8z',
  send: 'M4 12l16-8-6 16-3-7z',
  undo: 'M9 14L4 9l5-5M4 9h11a5 5 0 0 1 0 10h-3',
  redo: 'M15 14l5-5-5-5M20 9H9a5 5 0 0 0 0 10h3',
  lock: 'M6 11h12v9H6zM8 11V8a4 4 0 0 1 8 0v3',
  brush: 'M14 4l6 6-8 8-6-6zM6 12l-2 6 6-2M17 7l-3-3',
  sliders: 'M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0M14 4v4M8 10v4M16 16v4',
  eye: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z',
  dl: 'M12 4v11M7 10l5 5 5-5M5 20h14',
  file: 'M6 3h8l4 4v14H6zM14 3v4h4',
  up: 'M12 20V8M7 13l5-5 5 5M5 4h14',
  new: 'M12 8v8M8 12h8M5 3h14v18H5z',
};
const icon = (n) =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${ICONS[n]}"/></svg>`;
const paintIcons = (root) => root.querySelectorAll('.ic[data-i]').forEach((e) => (e.innerHTML = icon(e.dataset.i)));
paintIcons(document);

// ---------- three.js scene
const cv = $('cv'),
  renderer = new T.WebGLRenderer({canvas: cv, antialias: true});
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
const scene = new T.Scene();
scene.background = new T.Color(0x141619);
scene.fog = new T.Fog(0x141619, 700, 1400); // pushed out in view() when several plates are visible
let bedPlates = [],
  overhangs = false, // used by the render loop, which starts right away
  PV = null; // layer preview (ditto)
const persp = new T.PerspectiveCamera(38, 1, 1, 3000);
persp.up.set(0, 0, 1);
const ortho = new T.OrthographicCamera(-1, 1, 1, -1, -3000, 6000);
ortho.up.set(0, 0, 1);
let cam = persp,
  orthoH = 300; // orthoH = visible height in mm at zoom 1
const ctl = new OrbitControls(cam, cv);
ctl.enableDamping = true;
ctl.maxPolarAngle = Math.PI; // you can always look from below
// gizmo (three.js TransformControls): X/Y arrows to move, X/Y/Z rings to rotate in 15° steps; free-rotate ball and screen ring removed (confusing on a phone)
const tc = new TransformControls(cam, cv);
const SCALE_DAMP = matchMedia('(pointer:coarse)').matches ? 0.25 : 0.5;
let GZ = 'move',
  LAY = null,
  pv0 = null,
  zone = null,
  selPart = null; // {id, i}: a volume picked in the object list — the gizmo then moves/rotates/scales only that volume
const gzPart = () => {
  const pm = selPart && selected?.id === selPart.id ? byId(selPart.id)?.parts[selPart.i]?.mesh : null;
  pm?.parent.updateMatrixWorld(true); // freshly rebuilt object: world matrix not computed yet
  return pm;
}; // GZ: 'move' | 'rotate' | 'scale'; LAY = id of the object whose next tap picks the face to lay on the bed
const pivot = new T.Object3D(); // the gizmo drives this proxy at the object's bbox centre; the delta is applied to the object (rotation about the centre, not the mesh origin)
// snap zone by the finger's distance from the centre, live while dragging: [upper limit, snap, label, ring radius] in gizmo units (rings: ROT_RINGS in TransformControls.js)
const SNAP = [
  [0.52, null, 'free', 0.46],
  [0.64, Math.PI / 36, '5°', 0.58],
  [Infinity, Math.PI / 12, '15°', 0.7],
];
const dot = new T.Mesh(
  new T.SphereGeometry(1, 16, 12),
  new T.MeshBasicMaterial({color: 0xffffff, depthTest: false, depthWrite: false, transparent: true})
);
dot.renderOrder = Infinity;
dot.visible = false;
tc.addEventListener('ring', (e) => {
  // finger position on the ring plane → zone + white dot on that zone's ring
  const k = tc._gizmo.picker.rotate.children[0].scale.x;
  zone = SNAP.find(([lim]) => e.point.length() / k < lim);
  tc.rotationSnap = zone[1];
  tc._gizmo.ringZone = SNAP.indexOf(zone); // the gizmo (not the controls) draws the rings
  dot.position
    .copy(e.point)
    .setLength(zone[3] * k)
    .add(tc.worldPositionStart);
  dot.scale.setScalar(k * 0.05);
  dot.visible = true;
});
// no free-rotate ball and screen ring; moving: the middle and its square move on the bed, only the Z arrow lifts and sinks
for (const g of ['gizmo', 'picker', 'helper'])
  for (const h of [...tc._gizmo[g].rotate.children, ...tc._gizmo[g].translate.children]) {
    if (['E', 'XYZE', 'XZ', 'YZ'].includes(h.name)) h.removeFromParent();
    if (h.name === 'XYZ') h.name = 'XY';
  }
tc.addEventListener('dragging-changed', (e) => (ctl.enabled = !e.value));
const about = (c, D) =>
  new T.Matrix4().makeTranslation(c).multiply(D).multiply(new T.Matrix4().makeTranslation(c.clone().negate())); // D around the point c
const turn = (q) => new T.Matrix4().makeRotationFromQuaternion(q);
tc.addEventListener('mouseDown', () => {
  const o = selected,
    from = pivot.position.clone();
  if (gzPart()) {
    pv0 = {part: true, from, q: pivot.quaternion.clone()};
    return;
  }
  const b = bbox(o),
    m0 = o.group.matrix.clone(),
    own = m0.clone().invert(), // both points in the object's own coordinates: they go along when someone else moves it meanwhile
    c = from.clone().sub(plateOffset(o.plate));
  // it turns about its centre c and grows from its bottom centre a, which stays on the bed
  pv0 = {from, m0, z: b.min.z, a: c.clone().setZ(b.min.z).applyMatrix4(own), c: c.applyMatrix4(own)};
});
// how far a scale handle was pulled; s0 = the scale before. three.js scales by the ratio of finger distances from the (small)
// gizmo centre: +39 % for a 30 px drag. Damp it, finger more than mouse, and round the result to whole percent.
// ponytail: fixed factors, tune SCALE_DAMP if it still feels off on a given screen
function pulled(s0) {
  const all = tc.axis === 'XYZ',
    s = pivot.scale.toArray().map((v, i) => {
      if (v === 1) return 1; // an axis that isn't pulled stays exact
      const f = Math.max(0.02, all ? v ** SCALE_DAMP : 1 + (v - 1) * SCALE_DAMP),
        was = s0[all ? 0 : i]; // all three together keep their ratio
      return Math.max(1, Math.round(f * was * 100)) / 100 / was;
    });
  toast(s.map((v, i) => Math.round(v * s0[i] * 100)).join(' × ') + ' %');
  return new T.Matrix4().makeScale(...s);
}
tc.addEventListener('objectChange', gzDraw);
function gzDraw() {
  const p = pv0,
    o = selected && byId(selected.id);
  if (!p || !o) return;
  const c = p.part ? p.from : p.c.clone().applyMatrix4(p.m0); // a volume: world coordinates, an object: its plate's
  let D;
  if (tc.mode === 'translate') {
    const d = pivot.position.clone().sub(p.from);
    D = new T.Matrix4().makeTranslation(d);
    if (!p.part && tc.axis === 'Z') {
      const z = Math.round((p.z + d.z) * 10) / 10;
      toast(z ? `${Math.abs(z)} mm ${z > 0 ? 'above' : 'below'} the bed` : 'On the bed');
    }
  } else if (tc.mode === 'rotate') {
    D = about(c, turn(pivot.quaternion));
    if (zone)
      toast(
        `${Math.round(T.MathUtils.radToDeg(tc.rotationAngle))}° · ${zone[2] === 'free' ? 'free' : zone[2] + ' steps'}`
      );
  } else if (p.part)
    D = about(
      c,
      turn(p.q)
        .multiply(pulled([1, 1, 1]))
        .multiply(turn(p.q.clone().invert()))
    );
  else {
    // along the object's own axes (no shear)
    const s0 = new T.Vector3().setFromMatrixScale(p.m0).toArray();
    return place(o.group, p.m0.clone().multiply(about(p.a, pulled(s0))));
  }
  if (!p.part) return place(o.group, D.multiply(p.m0));
  // the volume's mesh sits in the object group: local = G⁻¹·D·G
  const pm = gzPart(),
    G = o.group.matrixWorld;
  if (!pm) return; // volumes were added or removed elsewhere meanwhile
  p.d = D;
  pm.matrixAutoUpdate = false;
  pm.matrix.copy(G).invert().multiply(D).multiply(G);
  pm.matrixWorldNeedsUpdate = true;
}
tc.addEventListener('mouseUp', async () => {
  const p = pv0,
    o = selected,
    pm = gzPart();
  dot.visible = false;
  zone = pv0 = null;
  if (pm) {
    pm.matrix.identity();
    pm.matrixAutoUpdate = true;
  }
  if (!p || !o) return; // cancelled
  if (p.part) {
    if (!p.d || !pm) return;
    const P = o.group.parent.matrixWorld; // the server works in plate coordinates
    const r = await op({
      op: 'xform_part',
      id: o.id,
      part: selPart.i,
      d: P.clone().invert().multiply(p.d).multiply(P).elements,
    });
    if (r?.msg) toast(r.msg);
    else apply();
    return;
  }
  const g = o.group;
  if (g.matrix.elements.every((v, i) => Math.abs(v - p.m0.elements[i]) < 1e-6)) return;
  if (tc.mode === 'scale') lift(o, p.z - bbox(o).min.z); // tilted and scaled along one axis: its lowest point is another one now
  sendMove(o);
});
function gizmo() {
  if (LAY && (PM || selected?.id !== LAY)) LAY = null; // something else was chosen meanwhile
  // show on the selected object unless painting / previewing
  const o = selected && GZ && !PM && !PV && !LAY ? selected : null; // hidden while picking a face so the tap reaches the mesh
  if (!o) {
    tc.detach();
    dot.visible = false; // no mouseUp comes when the object goes away in the middle of a turn
  } else {
    if (!tc.dragging) {
      const pm = gzPart();
      pivot.position.copy(
        pm ? new T.Box3().setFromObject(pm).getCenter(new T.Vector3()) : bbox(o).getCenter(new T.Vector3())
      );
      pivot.scale.set(1, 1, 1);
      if (GZ === 'scale') pivot.quaternion.copy(o.group.quaternion);
      else pivot.quaternion.identity();
    }
    tc.attach(pivot);
    tc.setMode({move: 'translate', rotate: 'rotate', scale: 'scale'}[GZ]);
    tc.setSize(GZ === 'rotate' ? 0.85 : 0.7); // rotate bigger: three ring zones need finger room
  }
  const gb = document.querySelector('[data-a=gz]'),
    ICN = {move: 'move', rotate: 'rot3', scale: 'scale'};
  gb.title = `${GZ[0].toUpperCase() + GZ.slice(1)} — tap to pick move / rotate / scale`;
  gb.firstElementChild.innerHTML = icon(ICN[GZ]);
  for (const b of document.querySelectorAll('#gzMenu [data-a]')) b.classList.toggle('on', b.dataset.a === 'gz-' + GZ);
  document.querySelector('[data-a=lay]').classList.toggle('on', !!LAY);
}
scene.add(new T.HemisphereLight(0xffffff, 0x30343a, 1.5));
const dl = new T.DirectionalLight(0xffffff, 1.6);
dl.position.set(120, -220, 320);
scene.add(dl);
const dl2 = new T.DirectionalLight(0xffffff, 0.5);
dl2.position.set(-200, 200, 120);
scene.add(dl2);

let S = null,
  mix = [],
  objs = [],
  selected = null,
  wipeMeshes = [],
  projName = '',
  curPlate = 1,
  plateGroups = [],
  plateKey = '',
  lastView = 'iso';
const root = new T.Group();
scene.add(root);
scene.add(tc.getHelper());
scene.add(pivot);
scene.add(dot);

function resize() {
  const w = innerWidth,
    h = innerHeight,
    sheet = $('sheet').getBoundingClientRect();
  renderer.setSize(w, h, false); // clears the canvas
  if (PV) PV.dirty = true;
  persp.aspect = w / h;
  persp.updateProjectionMatrix();
  if (cam === ortho)
    Object.assign(ortho, {
      left: (-orthoH * w) / h / 2,
      right: (orthoH * w) / h / 2,
      top: orthoH / 2,
      bottom: -orthoH / 2,
    });
  // keep the model centred in the free area above the bottom sheet (phones) / left of the side panel (desktop)
  const wide = WIDE.matches,
    dy = wide ? 0 : (h - sheet.top) / 2 - 30,
    dx = wide ? sheet.width / 2 - 30 : -30; // also clear the left tool rail
  // the rail wraps into more columns above the sheet; the full sheet just covers it
  if (wide || $('sheet').dataset.state !== 'full') $('rail').style.setProperty('--free', (wide ? h : sheet.top) + 'px');
  cam.setViewOffset(w, h, dx, dy, w, h);
  cam.updateProjectionMatrix();
}
addEventListener('resize', resize);
new ResizeObserver(resize).observe($('sheet'));
$('sheet').addEventListener('transitionend', resize);
resize();
(function loop() {
  ctl.update();
  for (const bp of bedPlates) {
    // looking from below (or overhang view): the bed plates become see-through
    const see = overhangs || cam.position.z < 0;
    if (bp.material.transparent !== see) {
      Object.assign(bp.material, {transparent: see, opacity: see ? 0.25 : 1, needsUpdate: true});
      if (PV) PV.dirty = true;
    }
  }
  // the layer preview can be millions of beads: redraw it only when the view, layer or colours change (phone battery).
  // OrbitControls jitters the last digits of an idle camera, so compare with a tolerance (mm)
  const m = PV && [...cam.matrixWorld.elements, ...cam.projectionMatrix.elements];
  if (!PV || PV.dirty || !PV.m || m.some((v, i) => Math.abs(v - PV.m[i]) > 1e-4)) {
    renderer.render(scene, cam);
    if (PV) Object.assign(PV, {dirty: false, m});
  }
  requestAnimationFrame(loop);
})();
document.addEventListener('visibilitychange', () => PV && (PV.dirty = true)); // the picture can get lost in the background

// ---------- colours, mixes
const nPhys = () => S.filaments.length;
const hex2 = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
let MIXER = null;
req('mixer.json').then((m) => {
  if (m.error) return;
  MIXER = m;
  if (S) refresh();
});
function blend(a, b, pct) {
  // FilamentMixer pigment blend (Snapmaker Orca's model); RGB average until the coefficients load
  const x = [...hex2(a), ...hex2(b), pct / 100];
  if (pct <= 0) return a;
  if (pct >= 100) return b;
  if (!MIXER)
    return (
      '#' +
      hex2(a)
        .map((v, i) =>
          Math.round((v * (100 - pct)) / 100 + (hex2(b)[i] * pct) / 100)
            .toString(16)
            .padStart(2, '0')
        )
        .join('')
    );
  const out = [0, 0, 0].map((_, c) => MIXER.intercept[c]);
  for (let i = 0; i < MIXER.powers.length; i++) {
    let f = 1;
    const pw = MIXER.powers[i];
    for (let j = 0; j < 7; j++) if (pw[j]) f *= x[j] ** pw[j];
    for (let c = 0; c < 3; c++) out[c] += f * MIXER.coef[i][c];
  }
  return (
    '#' +
    out
      .map((v) =>
        Math.max(0, Math.min(255, Math.trunc(v)))
          .toString(16)
          .padStart(2, '0')
      )
      .join('')
  );
}
const fcol = (n) => S.filaments[n - 1]?.colour || '#888';
const colour = (n) => {
  if (n <= nPhys()) return fcol(n);
  const k = n - nPhys() - 1;
  if (S.mix_colours?.[k]) return S.mix_colours[k];
  const m = mix[k];
  return m ? blend(fcol(m.a), fcol(m.b), m.pct) : '#888';
};
const ink = (c) => {
  const [r, g, b] = hex2(c);
  return r * 0.3 + g * 0.59 + b * 0.11 > 150 ? '#141619' : '#fff';
};
const chipBg = (n) => {
  // mix colour + a corner striped with its components
  const m = mix[n - nPhys() - 1];
  if (!m) return colour(n);
  const st = 28 / m.ids.length;
  return `linear-gradient(135deg, ${colour(n)} 0 72%, ${m.ids.map((id, i) => `${fcol(id)} ${72 + i * st}% ${72 + (i + 1) * st}%`).join(', ')})`;
};
// mix rows (Orca mixed_filament_definitions): pairs 'a,b,en,custom,pctB'; 3-4 components add 'g<ids>' + 'w<w1/w2/..>'
function parseMix(s) {
  return s
    .split(';')
    .filter(Boolean)
    .map((r) => {
      const t = r.split(','),
        a = +t[0],
        b = +t[1],
        pct = +(t.length === 4 ? t[3] : t[4]);
      const g = (t.slice(5).find((x) => /^g./i.test(x)) || '').slice(1),
        w = (t.slice(5).find((x) => /^w./i.test(x)) || '').slice(1);
      const gi = g ? (g.includes('/') ? g.split('/').filter(Boolean).map(Number) : [...g].map(Number)) : [];
      let ids = [a, b],
        ws = [100 - pct, pct];
      if (gi.length >= 3) {
        ids = gi;
        ws = w ? w.split('/').map(Number) : gi.map(() => 1);
      }
      const gr = (t.slice(5).find((x) => /^r1\/[\d.]+\/[\d.]+$/i.test(x)) || '').split('/'); // Z gradient: A share bottom/top
      const grad = gr.length === 3 ? [Math.round(100 * gr[1]), Math.round(100 * gr[2])] : null;
      if (grad) ws = [(grad[0] + grad[1]) / 2, 100 - (grad[0] + grad[1]) / 2];
      const tot = ws.reduce((p, q) => p + q, 0) || 1;
      return {
        raw: r,
        grad,
        en: t[2] !== '0',
        ids,
        weights: ws.map((x) => Math.round((100 * x) / tot)),
        a: ids[0],
        b: ids[1],
        pct,
      };
    })
    .filter((m) => m.en && m.ids.every(Boolean));
}
const mixLabel = (m) =>
  `${m.ids.join('+')} · ${m.grad ? `${m.grad[0]}→${m.grad[1]} % up` : `${m.weights.join('/')} %`}`;
const fname = (n) => {
  const m = mix[n - nPhys() - 1];
  return n <= nPhys() ? S.filaments[n - 1].type : m ? mixLabel(m) : 'no longer there';
};
const sameRecipe = (m, ids, ws) => {
  const k = (i, w) =>
    i
      .map((x, j) => `${x}:${w[j]}`)
      .sort()
      .join(',');
  return k(m.ids, m.weights) === k(ids, ws);
};
function blendMulti(ids, ws) {
  // Orca blend_color_multi: weighted pairwise pigment blend, heaviest first
  const p = ids
    .map((id, i) => [id, ws[i]])
    .filter((x) => x[1] > 0)
    .sort((x, y) => y[1] - x[1] || x[0] - y[0]);
  if (!p.length) return '#000000';
  let acc = fcol(p[0][0]),
    tot = p[0][1];
  for (const [id, w] of p.slice(1)) {
    acc = blend(acc, fcol(id), (100 * w) / (tot + w));
    tot += w;
  }
  return acc;
}

// ---------- UI helpers
let toastT;
function toast(t, err) {
  const e = $('toast');
  e.textContent = t;
  e.className = err ? 'err' : '';
  e.hidden = false;
  clearTimeout(toastT);
  toastT = setTimeout(() => (e.hidden = true), err ? Math.max(6000, 60 * t.length) : 2500); // long ones need reading time
}
$('toast').onclick = () => ($('toast').hidden = true);
function summary() {
  if (!S) return;
  $('sumTitle').textContent = projName || 'New project';
  const p = objs.reduce((a, o) => a + o.parts.length, 0);
  $('sumSub').textContent =
    `${count(objs.length, 'object')} · ${count(p, 'part')} · ${count(nPhys(), 'filament')}${mix.length ? ` + ${mix.length} mix` : ''}`;
}
// foot = buttons under the scrolling body; partOf = id of the object whose part numbers the dialog refers to
let modalPart = null;
function modal(title, body, foot = [], partOf = null) {
  $('mtitle').textContent = title;
  $('mbody').replaceChildren(body);
  $('mfoot').replaceChildren(...foot);
  $('mfoot').hidden = !foot.length;
  $('modal').hidden = false;
  $('mbody').scrollTop = 0; // the browser keeps the place of the last dialog
  modalPart = partOf;
}
const closeModal = () => {
  $('modal').hidden = true;
  $('mbody').replaceChildren(); // stops the monitor's timers, forgets the dialog
  $('mfoot').replaceChildren();
};
$('mclose').onclick = closeModal;
let pressed = null; // a click whose press began inside the box (selecting text) ends on the backdrop, but must not close
$('modal').onpointerdown = (e) => (pressed = e.target);
$('modal').onclick = (e) => {
  if (e.target === $('modal') && pressed === e.target) closeModal();
};

// sheet: tap / drag the handle between peek, half, full
const states = ['peek', 'half', 'full'];
let gy = null;
$('grab').onpointerdown = (e) => {
  gy = e.clientY;
  $('grab').setPointerCapture(e.pointerId);
};
$('grab').onpointerup = (e) => {
  const d = gy == null ? 0 : e.clientY - gy,
    i = states.indexOf($('sheet').dataset.state);
  gy = null;
  $('sheet').dataset.state =
    Math.abs(d) < 8 ? states[(i + 1) % 3] : states[Math.max(0, Math.min(2, i + (d < 0 ? 1 : -1)))];
};
$('tabs').onclick = (e) => {
  const t = e.target.dataset.t;
  if (!t) return;
  if (t === 'fil') loadPrinter();
  for (const b of $('tabs').children) b.classList.toggle('on', b.dataset.t === t);
  for (const k of ['obj', 'fil', 'prn']) $('tab-' + k).hidden = k !== t;
};

// ---------- 3MF matrix (12 numbers, row vectors) <-> three.js
function setM(g, m) {
  place(g, new T.Matrix4().set(m[0], m[3], m[6], m[9], m[1], m[4], m[7], m[10], m[2], m[5], m[8], m[11], 0, 0, 0, 1));
}
// the group shows exactly this matrix; put together again from its parts it would lose a skew. The parts are only for reading,
// with the meaning of Session.decompose: mirrored = negative scale.x, rotation = that of the X axis and the XY plane
function place(g, M) {
  g.matrix.copy(M);
  g.matrix.decompose(g.position, g.quaternion, g.scale);
  const X = new T.Vector3().setFromMatrixColumn(M, 0).divideScalar(g.scale.x),
    Y = new T.Vector3().setFromMatrixColumn(M, 1);
  Y.addScaledVector(X, -Y.dot(X)).normalize();
  g.quaternion.setFromRotationMatrix(new T.Matrix4().makeBasis(X, Y, X.clone().cross(Y)));
  g.matrixWorldNeedsUpdate = true;
}
function getM(g) {
  const e = g.matrix.elements;
  return [e[0], e[1], e[2], e[4], e[5], e[6], e[8], e[9], e[10], e[12], e[13], e[14]];
}
const lift = (o, dz) => place(o.group, new T.Matrix4().makeTranslation(0, 0, dz).multiply(o.group.matrix));
// exact and only over the printed volumes, like Session.bbox: what the dialog shows must be what the server means
// Every vertex of a big model takes 0.1 s and more on a phone: the box is kept as long as the object only moves
const bbox = (o) => {
  o.group.updateWorldMatrix(true, true);
  const solid = o.parts.filter((p) => p.type === 'normal_part'),
    own = solid.length ? solid : o.parts,
    M = o.group.matrixWorld,
    at = new T.Vector3().setFromMatrixPosition(M),
    key = [M.elements.slice(0, 11), ...own.map((p) => [p.mesh.id, p.mesh.matrix.elements])].join();
  if (o.box?.key !== key) {
    const b = new T.Box3();
    for (const p of own) b.expandByObject(p.mesh, true);
    o.box = Object.assign(b.translate(at.clone().negate()), {key}); // from the object's origin
  }
  return new T.Box3().copy(o.box).translate(at);
};

// ---------- server state -> scene (the server is the single source of truth; this page only renders it and sends ops)
const geoCache = {},
  meshCache = new Map(); // part mesh key -> BufferGeometry: an unchanged part is never downloaded twice
const b64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
function geoFor(gid) {
  return (geoCache[gid] ??= fetch(`/api/geo/${gid}?have=${[...meshCache.keys()].join(',')}`)
    .then((r) => r.json())
    .then((g) =>
      g.parts.map((p) => {
        let geo = meshCache.get(p.key);
        if (!geo) {
          geo = new T.BufferGeometry();
          geo.setAttribute('position', new T.BufferAttribute(new Float32Array(b64(p.pos).buffer), 3));
          geo.computeVertexNormals();
          meshCache.set(p.key, geo);
        }
        return {geo, key: p.key, paint: p.paint, type: p.type || 'normal_part'};
      })
    )
    .catch((e) => {
      delete geoCache[gid];
      throw e;
    })); // never cache a failure
}
// drop what no object uses any more: every opened project brings new geometry
function pruneGeo() {
  const gids = new Set(objs.map((o) => o.gid)),
    keys = new Set(objs.flatMap((o) => o.parts.map((p) => p.key)));
  for (const g of Object.keys(geoCache)) if (!gids.has(g)) delete geoCache[g];
  for (const k of meshCache.keys()) if (!keys.has(k)) meshCache.delete(k);
}
const free = (group) =>
  group.traverse((m) => {
    m.geometry?.dispose();
    m.material?.map?.dispose();
    m.material?.dispose();
  });
function material() {
  return new T.MeshStandardMaterial({roughness: 0.55, metalness: 0.02, side: T.DoubleSide});
}
function makeObj(o, parts) {
  const g = new T.Group();
  g.matrixAutoUpdate = false; // see place()
  root.add(g);
  const ob = {id: o.id, gid: o.gid, group: g, parts: []};
  parts.forEach(({geo, key, paint: pp, type}) => {
    const own = new T.BufferGeometry();
    own.setAttribute('position', geo.getAttribute('position'));
    own.setAttribute('normal', geo.getAttribute('normal'));
    const paint = pp ? b64(pp.s) : null;
    if (paint) own.setAttribute('color', new T.BufferAttribute(new Float32Array(paint.length * 9), 3)); // own colours per instance
    const mat = material();
    mat.vertexColors = !!paint;
    if (type !== 'normal_part') Object.assign(mat, {transparent: true, opacity: 0.38, depthWrite: false}); // modifiers & co. are see-through volumes
    const mesh = new T.Mesh(own, mat);
    mesh.userData.obj = ob;
    if (type !== 'normal_part') mesh.renderOrder = 2;
    g.add(mesh);
    const part = {mesh, key, paint, saved: paint, type}; // paint = what is shown, saved = what the server has
    ob.parts.push(part);
    setLeaves(part, pp);
  });
  return ob;
}
const byId = (id) => objs.find((o) => o.id === id);

let loading = 0,
  latest = null, // the newest state received; S is the one on the screen (geometry may still be loading)
  shown = -1; // its rev
// no argument = draw the newest state again, e.g. after a drag that was not accepted
async function apply(st = latest) {
  latest = st;
  const seq = ++loading,
    geos = new Map();
  // only objects that are new or whose mesh (shape) changed need geometry; paint-only changes fetch colours
  try {
    await busy(
      Promise.all(
        st.objects
          .filter((so) => byId(so.id)?.shape !== so.shape || !byId(so.id))
          .map(async (so) => geos.set(so.id, await geoFor(so.gid)))
      )
    );
  } catch (e) {
    if (seq === loading) toast('Could not load geometry, retrying…', true);
    setTimeout(() => seq === loading && apply(st), 1500);
    return;
  }
  if (seq !== loading) return; // a newer state arrived meanwhile
  const at = S && plateOffset(curPlate);
  const brush = PM && mix[PM.state - nPhys() - 1]?.raw; // painting with a mix: its number can change, or it is gone
  if (S && st.plates < S.plates) {
    // a plate is gone (deleted elsewhere, or empty and tidied up by Arrange): mine may have another number now
    const mine = st.objects.find((o) => S.objects.some((q) => q.id === o.id && q.plate === curPlate));
    if (mine) curPlate = mine.plate;
  }
  S = st;
  mix = parseMix(st.mix || '');
  if (brush) PM.state = nPhys() + 1 + mix.findIndex((m) => m.raw === brush);
  if (PM && (brush ? PM.state === nPhys() : PM.state > nPhys() + mix.length)) {
    PM.state = Math.min(2, nPhys());
    toast(`The colour you were painting with is gone, now it is filament ${PM.state}`, true);
  }
  projName = st.name || '';
  $('projName').textContent = projName || 'New project';
  buildPlates(st);
  if (!at?.equals(plateOffset(curPlate))) view(lastView); // first state, or the current plate is gone or elsewhere now
  // reconcile objects
  const want = new Map(st.objects.map((o) => [o.id, o]));
  for (const o of objs.filter((o) => !want.has(o.id) || want.get(o.id).shape !== o.shape)) {
    // volumes added or removed: a volume picked by its number would now be another one
    if (want.get(o.id)?.parts.length !== o.parts.length) {
      if (selPart?.id === o.id) selPart = null;
      if (modalPart === o.id && !$('modal').hidden) {
        closeModal();
        toast(`The parts of ${o.name} have changed`, true);
      }
    }
    o.group.removeFromParent();
    free(o.group);
    objs.splice(objs.indexOf(o), 1);
  }
  for (const so of st.objects) {
    let o = byId(so.id);
    if (!o) {
      o = makeObj(so, geos.get(so.id));
      o.group.visible = !PV;
      o.shape = so.shape;
      o.gid = so.gid;
      objs.push(o);
    } else if (o.gid !== so.gid) {
      o.gid = so.gid;
      o.painted = refreshPaint(o, so.gid);
    } // same mesh, new paint/names (incl. undo/redo)
    o.lock = so.lock || null;
    o.role = so.role || null;
    Object.assign(o, {name: so.name, m: so.m, cfg: so.cfg, pcfg: so.pcfg || []});
    o.parts.forEach((p, i) => {
      p.extruder = so.ext[i];
      p.name = so.parts[i].name;
      p.type = so.parts[i].type;
      p.cfg = (so.pcfg || [])[i] || {};
    });
    // not while our own move of it is on its way: it stays where it was put down
    if (!o.wait) {
      o.plate = so.plate || 1;
      const pg = plateGroups[o.plate - 1] || plateGroups[0],
        held = drag?.o === o.id ? drag : tc.dragging && selected?.id === o.id ? pv0 : null;
      if (o.group.parent !== pg) pg.add(o.group);
      setM(o.group, so.m);
      if (held?.m0) held.m0.copy(o.group.matrix); // the drag goes on from there: a turn made elsewhere meanwhile is kept
      if (held) held === drag ? dragDraw() : gzDraw();
    }
  }
  objs.sort((a, c) => st.objects.findIndex((o) => o.id === a.id) - st.objects.findIndex((o) => o.id === c.id));
  if (selected && !byId(selected.id)) selected = null;
  else if (selected) selected = byId(selected.id);
  if (PM && PM.o !== byId(PM.o.id)) {
    const n = byId(PM.o.id);
    if (n) {
      PM.o = n;
      pbTri();
    } else closePaint();
  }
  // wipe tower: each plate has its own position (st.wipe.pos[i] = [x, y])
  wipeMeshes.forEach(
    (w, i) => (w.visible = (st.wipe.need?.[i] ?? st.wipe.enabled) && !PV && objs.some((o) => o.plate === i + 1))
  );
  $('slice').disabled = $('save').disabled = false;
  if (st.slicing) asked = false; // the server has taken it over
  showSlicing();
  $('undo').disabled = !st.can_undo;
  $('redo').disabled = !st.can_redo;
  if (PM) pbChips();
  globalSettings();
  refresh();
  if (PROFS && st.profiles_rev === profsRev) profilesCard();
  else loadProfiles();
  // last slice result
  $('modeSeg').lastElementChild.disabled = !st.result?.ok;
  $('modeSeg').lastElementChild.classList.toggle('old', !!st.result?.stale); // reads "Layers (old)"
  if (st.result) showResult(st.result);
  else {
    $('result').hidden = true;
    $('slice').classList.remove('quiet', 'attn');
  }
  if (pvWant && (!st.result?.ok || PV?.parts.some((P) => P.plate > plateGroups.length))) closePreview();
  else if (pvWant && pvWant !== pvKey(st.result)) openPreview(st.result); // sliced again, here or by someone else
  for (const P of PV?.parts || []) P.grp.position.copy(plateOffset(P.plate)); // another plate more or less moves the grid
  pruneGeo();
  shown = st.rev;
}

// ---------- plates: Orca's grid (~sqrt(n) columns, 1/5 gap); objects live in plate-local coordinates
const plateCols = (n) => {
  const v = Math.sqrt(n),
    r = Math.round(v);
  return v > r ? r + 1 : Math.max(1, r);
};
function plateOffset(p) {
  const n = S?.plates || 1,
    c = plateCols(n),
    i = p - 1,
    b = S.bed;
  return new T.Vector3((i % c) * (b.x1 - b.x0) * 1.2, -Math.floor(i / c) * (b.y1 - b.y0) * 1.2, 0);
}
function plateLabel(n) {
  const cv2 = document.createElement('canvas');
  cv2.width = cv2.height = 128;
  const g = cv2.getContext('2d');
  g.fillStyle = 'rgba(255,255,255,.12)';
  g.beginPath();
  g.arc(64, 64, 60, 0, 7);
  g.fill();
  g.fillStyle = '#c9d0d6';
  g.font = 'bold 72px system-ui';
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.fillText(n, 64, 68);
  const s = new T.Sprite(new T.SpriteMaterial({map: new T.CanvasTexture(cv2), depthWrite: false}));
  s.scale.set(22, 22, 1);
  return s;
}
function buildPlates(st) {
  const key = (st.plates || 1) + JSON.stringify(st.bed) + (st.wipe.enabled ? 'w' : '');
  if (key === plateKey) return;
  plateKey = key;
  for (const g of plateGroups) {
    for (const o of objs) if (o.group.parent === g) root.add(o.group);
    root.remove(g);
    free(g);
  }
  plateGroups = [];
  bedPlates = [];
  wipeMeshes = [];
  for (let p = 1; p <= (st.plates || 1); p++) {
    const g = new T.Group();
    g.position.copy(plateOffset(p));
    g.userData.plate = p;
    const bm = bedMesh(st.bed);
    g.add(bm);
    bedPlates.push(bm.userData.plate);
    if ((st.plates || 1) > 1) {
      const l = plateLabel(p);
      l.position.set(st.bed.x0 + 14, st.bed.y0 - 16, 0);
      g.add(l);
    }
    if (st.wipe.enabled) {
      const w = new T.Mesh(
        new T.BoxGeometry(1, 1, 40),
        new T.MeshStandardMaterial({color: 0xffffff, transparent: true, opacity: 0.18, roughness: 1})
      );
      w.add(new T.LineSegments(new T.EdgesGeometry(w.geometry), new T.LineBasicMaterial({color: 0x9aa3ab})));
      g.add(w);
      wipeMeshes.push(w);
    }
    root.add(g);
    plateGroups.push(g);
  }
  if (curPlate > plateGroups.length) curPlate = plateGroups.length;
}
function plateAt(world) {
  // plate whose bed contains this world point
  const b = S.bed;
  for (let p = 1; p <= (S.plates || 1); p++) {
    const o = plateOffset(p);
    if (world.x >= b.x0 + o.x && world.x <= b.x1 + o.x && world.y >= b.y0 + o.y && world.y <= b.y1 + o.y) return p;
  }
  return null;
}
function setPlate(p) {
  curPlate = p;
  view(lastView);
  objList();
  showWipe();
  if (PV) pvLayer(); // it names the layers of the current plate
}

function bedMesh(b) {
  const cx = (b.x0 + b.x1) / 2,
    cy = (b.y0 + b.y1) / 2,
    g = new T.Group();
  const shape = new T.Shape(),
    r = 8;
  shape.moveTo(b.x0 + r, b.y0);
  shape.lineTo(b.x1 - r, b.y0);
  shape.quadraticCurveTo(b.x1, b.y0, b.x1, b.y0 + r);
  shape.lineTo(b.x1, b.y1 - r);
  shape.quadraticCurveTo(b.x1, b.y1, b.x1 - r, b.y1);
  shape.lineTo(b.x0 + r, b.y1);
  shape.quadraticCurveTo(b.x0, b.y1, b.x0, b.y1 - r);
  shape.lineTo(b.x0, b.y0 + r);
  shape.quadraticCurveTo(b.x0, b.y0, b.x0 + r, b.y0);
  const plate = new T.Mesh(
    new T.ExtrudeGeometry(shape, {depth: 3, bevelEnabled: false}),
    new T.MeshStandardMaterial({color: 0x24282d, roughness: 0.9})
  );
  plate.position.z = -3.05;
  g.add(plate);
  g.userData.plate = plate;
  const pts = [];
  for (let x = Math.ceil(b.x0 / 10) * 10; x <= b.x1; x += 10) pts.push(x, b.y0, 0, x, b.y1, 0);
  for (let y = Math.ceil(b.y0 / 10) * 10; y <= b.y1; y += 10) pts.push(b.x0, y, 0, b.x1, y, 0);
  const lg = new T.BufferGeometry();
  lg.setAttribute('position', new T.Float32BufferAttribute(pts, 3));
  g.add(new T.LineSegments(lg, new T.LineBasicMaterial({color: 0x3a3f46})));
  const ax = new T.BufferGeometry();
  ax.setAttribute(
    'position',
    new T.Float32BufferAttribute([cx, b.y0, 0.05, cx, b.y1, 0.05, b.x0, cy, 0.05, b.x1, cy, 0.05], 3)
  );
  g.add(new T.LineSegments(ax, new T.LineBasicMaterial({color: 0x4c525a})));
  // orientation hints lying on the bed; FRONT = low y (door side), each word reads facing outward from the bed
  for (const [txt, x, y, rot] of [
    ['FRONT', cx, b.y0 + 12, 0],
    ['BACK', cx, b.y1 - 12, Math.PI],
    ['LEFT', b.x0 + 12, cy, -Math.PI / 2],
    ['RIGHT', b.x1 - 12, cy, Math.PI / 2],
  ]) {
    const c = document.createElement('canvas');
    c.width = 256;
    c.height = 64;
    const q = c.getContext('2d');
    q.fillStyle = 'rgba(201,208,214,.55)';
    q.font = 'bold 44px system-ui';
    q.textAlign = 'center';
    q.textBaseline = 'middle';
    q.fillText(txt, 128, 34);
    const m = new T.Mesh(
      new T.PlaneGeometry(40, 10),
      new T.MeshBasicMaterial({map: new T.CanvasTexture(c), transparent: true, depthWrite: false})
    );
    m.position.set(x, y, 0.1);
    m.rotation.z = rot;
    g.add(m);
  }
  return g;
}

function view(v) {
  if (!S) return;
  lastView = v;
  {
    const k = plateCols(S.plates || 1) * 400;
    scene.fog.near = 700 * Math.max(1, k / 400);
    scene.fog.far = 1400 + k * 2;
  }
  const b = S.bed,
    po = plateOffset(curPlate),
    cx = (b.x0 + b.x1) / 2 + po.x,
    cy = (b.y0 + b.y1) / 2 + po.y,
    size = Math.max(b.x1 - b.x0, b.y1 - b.y0);
  const hf = 2 * Math.atan(Math.tan((persp.fov * Math.PI) / 360) * persp.aspect),
    dist = (size * 0.52) / Math.tan(Math.min(hf, (persp.fov * Math.PI) / 180) / 2);
  const p = {
    iso: [cx + dist * 0.3, cy - dist * 0.66, dist * 0.7],
    top: [cx, cy - 0.01, dist * 1.05],
    front: [cx, cy - dist, size * 0.12],
  }[v];
  cam.position.set(...p);
  ctl.target.set(cx, cy, 8);
  if (cam === ortho) {
    orthoH = 2 * dist * Math.tan((persp.fov * Math.PI) / 360);
    ortho.zoom = 1;
    resize();
  }
  ctl.update();
  for (const b of $('views').children)
    if (!['ovh', 'ortho'].includes(b.dataset.v)) b.classList.toggle('on', b.dataset.v === v);
}
$('views').onclick = (e) => {
  const v = e.target.dataset.v;
  if (!v) return;
  if (v === 'ortho') {
    setOrtho(cam !== ortho);
    e.target.classList.toggle('on', cam === ortho);
    return;
  }
  if (v === 'ovh') {
    overhangs = !overhangs;
    e.target.classList.toggle('on', overhangs);
    recolour();

    if (overhangs)
      toast(
        `White body, red = overhang below ${ovhAngle()}° from horizontal (Print › Support › Threshold angle) — look from below to see it`
      );
    return;
  }
  view(v);
};
function setOrtho(on) {
  // same framing when switching: ortho height = perspective view height at the target distance
  const from = cam,
    dir = from.position.clone().sub(ctl.target),
    tanh = Math.tan((persp.fov * Math.PI) / 360);
  if (on && from === persp) {
    orthoH = 2 * dir.length() * tanh;
    ortho.position.copy(persp.position);
    ortho.quaternion.copy(persp.quaternion);
    ortho.zoom = 1;
    cam = ortho;
  } else if (!on && from === ortho) {
    const d = orthoH / ortho.zoom / (2 * tanh);
    persp.position.copy(ctl.target).addScaledVector(dir.normalize(), d);
    persp.quaternion.copy(ortho.quaternion);
    cam = persp;
  }
  ctl.object = cam;
  tc.camera = cam;
  resize();
  ctl.update();
  toast(on ? 'Orthographic view' : 'Perspective view');
}
const ovhAngle = () => +(S?.overrides?.support_threshold_angle ?? S?.settings?.support_threshold_angle ?? 30) || 30;

const wipeXY = (i) => S.wipe.pos?.[i] || [S.wipe.x, S.wipe.y];
// server value -> field, unless the user is typing in it (its text differs from what was last put there)
const put = (i, v) => {
  if (document.activeElement !== i || i.value === (i.was ?? '')) i.value = i.was = String(v);
};
function showWipe(at) {
  // at = {i, x, y}: a tower being dragged; everything else comes from the scene
  wipeMeshes.forEach((w, i) => {
    const [x, y] = at?.i === i ? [at.x, at.y] : wipeXY(i),
      f = S.wipe.fps?.[i] || S.wipe.fp;
    w.scale.set(f[1] - f[0], f[3] - f[2], 1);
    w.position.set(x + (f[0] + f[1]) / 2, y + (f[2] + f[3]) / 2, 20);
    w.userData.at = [x, y];
  });
  const [x, y] = at ? [at.x, at.y] : wipeXY(curPlate - 1);
  put($('wx'), +x.toFixed(1));
  put($('wy'), +y.toFixed(1));
}
let wipeOf = 1; // the plate a typed position is for: tapping another one ends the typing after the switch
for (const id of ['wx', 'wy']) {
  $(id).onfocus = () => (wipeOf = curPlate);
  $(id).onchange = async (e) => {
    const [x, y] = wipeXY(wipeOf - 1),
      v = dec(e.target.value);
    e.target.was = e.target.value; // sent: from now on the server's value counts
    if (v !== '' && !isNaN(v)) await op({op: 'set_wipe', x, y, [id[1]]: +v, plate: wipeOf});
    showWipe();
  };
}

// ---------- panels
function refresh() {
  if (PV) PV.dirty = true;
  showWipe(drag?.wipe ? drag : null);
  recolour();
  objList();
  filTab();
  summary();
  gizmo();
  for (const b of document.querySelectorAll('#rail .sel')) {
    b.disabled = false;
    b.classList.toggle('off', !selected);
  }
  document.querySelector('[data-a=arr]').disabled = !objs.length;
}
// per-vertex colours of a geometry, created on first use
function colAttr(g) {
  if (!g.getAttribute('color'))
    g.setAttribute('color', new T.BufferAttribute(new Float32Array(g.getAttribute('position').count * 3), 3));
  return g.getAttribute('color');
}
function recolour() {
  const lim = -Math.cos((ovhAngle() * Math.PI) / 180),
    red = new T.Color('#ff3b30'),
    nm = new T.Matrix3(),
    nv = new T.Vector3(),
    pv = new T.Vector3(),
    ovh = overhangs && !PM; // painting needs the real colours
  for (const o of objs)
    for (const p of o.parts) {
      if (o.role) {
        const tc = {
          modifier_part: '#ffd166',
          negative_part: '#9aa3ab',
          support_blocker: '#ff4d4d',
          support_enforcer: '#4cd964',
        }[o.role];
        Object.assign(p.mesh.material, {transparent: true, opacity: 0.4, depthWrite: false});
        p.mesh.material.color.set(tc);
        p.mesh.renderOrder = 2;
        continue;
      }
      const picked = selected === o && selPart?.id === o.id ? o.parts[selPart.i] : null; // volume picked in the list
      const dim = selected && selected !== o; // unselected objects fade out
      const op_ = dim ? 0.22 : picked && p !== picked ? 0.3 : 1; // the picked volume stands out inside the ghosted rest
      if (p.type === 'normal_part' && p.mesh.material.opacity !== op_)
        Object.assign(p.mesh.material, {transparent: op_ < 1, opacity: op_, depthWrite: op_ === 1, needsUpdate: true});
      if (p.overlay && p.overlay.material.opacity !== op_)
        Object.assign(p.overlay.material, {
          transparent: op_ < 1,
          opacity: op_,
          depthWrite: op_ === 1,
          needsUpdate: true,
        });
      if (p.type !== 'normal_part') {
        const tc =
          {
            modifier_part: p.type === 'modifier_part' ? colour(p.extruder) : '#ffd166',
            negative_part: '#9aa3ab',
            support_blocker: '#ff4d4d',
            support_enforcer: '#4cd964',
          }[p.type] || '#ffd166';
        p.mesh.material.color.set(tc);
        p.mesh.material.opacity = dim ? 0.12 : picked ? (p === picked ? 0.95 : 0.2) : 0.38;
        continue;
      }
      if (ovh) {
        // faces pointing down steeper than the support threshold (and not lying on the bed) turn red
        const g = p.mesh.geometry,
          pos = g.getAttribute('position'),
          nrm = g.getAttribute('normal'),
          n = pos.count / 3;
        const c = colAttr(g);
        o.group.updateMatrixWorld(true);
        nm.getNormalMatrix(o.group.matrixWorld);
        const base = new T.Color('#f2f2f2'); // overhang view: neutral white body so red stays readable on red filaments
        for (let t = 0; t < n; t++) {
          nv.fromBufferAttribute(nrm, t * 3)
            .applyMatrix3(nm)
            .normalize();
          pv.fromBufferAttribute(pos, t * 3).applyMatrix4(o.group.matrixWorld);
          const v = nv.z < lim && pv.z > 0.3 ? red : base;
          for (let j = 0; j < 3; j++) c.setXYZ(t * 3 + j, v.r, v.g, v.b);
        }
        c.needsUpdate = true;
        p.mesh.material.vertexColors = true;
        p.mesh.material.color.set(0xffffff);
        p.mesh.material.needsUpdate = true;
      } else if (p.paint) {
        // painted part: per-triangle colours, unpainted triangles take the part's filament
        p.mesh.material.color.set(0xffffff);
        const c = colAttr(p.mesh.geometry),
          cache = {},
          col = new T.Color();
        for (let t = 0; t < p.paint.length; t++) {
          const k = p.paint[t] && p.paint[t] !== 255 ? p.paint[t] : p.extruder,
            v = (cache[k] ??= col.set(colour(k)).clone());
          for (let j = 0; j < 3; j++) c.setXYZ(t * 3 + j, v.r, v.g, v.b);
        }
        c.needsUpdate = true;
      } else if (mix[p.extruder - nPhys() - 1]?.grad) {
        // gradient mix: colour by height, squeezed into what Orca can print (sublayer between the height bounds)
        const m = mix[p.extruder - nPhys() - 1],
          v = Object.assign({}, S.settings, S.overrides),
          lh = +v.layer_height || 0.2,
          lo = Math.min(0.5, (+v.mixed_filament_height_lower_bound || 0.04) / lh),
          hi = Math.max(0.5, Math.min(1 - lo, (+v.mixed_filament_height_upper_bound || 0.16) / lh)),
          g = p.mesh.geometry,
          pos = g.getAttribute('position'),
          bb = new T.Box3().setFromObject(o.group),
          pv = new T.Vector3(),
          col = new T.Color(),
          cache = {};
        const c = colAttr(g),
          dz = Math.max(1e-6, bb.max.z - bb.min.z);
        o.group.updateMatrixWorld(true);
        for (let i = 0; i < pos.count; i++) {
          const t = (pv.fromBufferAttribute(pos, i).applyMatrix4(o.group.matrixWorld).z - bb.min.z) / dz,
            a = Math.round(100 * (lo + ((hi - lo) * (m.grad[0] + (m.grad[1] - m.grad[0]) * t)) / 100)), // squeezed like Session._mix_printable
            k = (cache[a] ??= col.set(blendMulti(m.ids, [a, 100 - a])).clone());
          c.setXYZ(i, k.r, k.g, k.b);
        }
        c.needsUpdate = true;
        p.mesh.material.color.set(0xffffff);
        if (!p.mesh.material.vertexColors) {
          p.mesh.material.vertexColors = true;
          p.mesh.material.needsUpdate = true;
        }
      } else {
        if (p.mesh.material.vertexColors) {
          p.mesh.material.vertexColors = false;
          p.mesh.material.needsUpdate = true;
        }
        p.mesh.material.color.set(colour(p.extruder));
      }
      if (p.paint && !p.mesh.material.vertexColors) {
        p.mesh.material.vertexColors = true;
        p.mesh.material.needsUpdate = true;
      }
      colourLeaves(p);
      if (p.overlay) p.overlay.visible = !ovh;
    }
}

function chip(n, onPick, multi, partOf) {
  const c = el('button', 'chip', n || '–');
  if (n) {
    c.style.background = chipBg(n);
    c.style.color = n > nPhys() ? '#fff' : ink(fcol(n));
    if (n > nPhys()) c.style.textShadow = '0 1px 2px #000';
  } else if (multi) {
    const cs = [...new Set(multi)].map(colour),
      st = 100 / cs.length;
    c.style.background = `linear-gradient(90deg, ${cs.map((x, i) => `${x} ${i * st}% ${(i + 1) * st}%`).join(',')})`;
    c.textContent = '';
  } else c.style.background = 'rgba(255,255,255,.08)';
  c.onclick = (e) => {
    e.stopPropagation();
    pickFilament(n, onPick, partOf);
  };
  return c;
}
function pickFilament(cur, onPick, partOf) {
  const g = el('div', 'grid'),
    shownMix = S.mix;
  for (let i = 1; i <= nPhys() + mix.length; i++) {
    const b = el('button', cur === i ? 'on' : '');
    b.style.background = chipBg(i);
    b.style.color = i > nPhys() ? '#fff' : ink(fcol(i));
    if (i > nPhys()) b.style.textShadow = '0 1px 2px #000';
    two(b, i, fname(i));
    b.onclick = () => {
      if (S.mix !== shownMix) {
        toast('The mixed colours have changed, pick again', true); // their numbers may mean others now
        return pickFilament(cur, onPick, partOf);
      }
      onPick(i);
      closeModal();
    };
    g.append(b);
  }
  modal('Filament', g, [], partOf);
}

const open = new Set();
const PTYPE = {
  modifier_part: 'Modifier',
  negative_part: 'Negative',
  support_blocker: 'Blocker',
  support_enforcer: 'Enforcer',
  normal_part: 'Part',
};
function objList() {
  const L = $('tab-obj');
  L.innerHTML = '';
  if (!objs.length && (S?.plates || 1) === 1) {
    L.append(el('div', 'empty', 'Empty plate — add an object with + or open a project'));
    return;
  }
  const n = S?.plates || 1;
  for (let p = 1; p <= n; p++) {
    const on = objs.filter((o) => o.plate === p);
    if (n > 1) {
      const h = el('div', 'plh' + (p === curPlate ? ' on' : ''));
      h.append(el('b', '', `Plate ${p}`), el('small', 'mut', count(on.length, 'object')), el('span', 'grow'));
      const ar = el('button', 'ibtn');
      ar.innerHTML = `<span class="ic">${icon('grid')}</span>`;
      ar.title = 'Arrange this plate';
      ar.onclick = async (e) => {
        e.stopPropagation();
        curPlate = p;
        const r = await op({op: 'arrange', plate: p});
        if (r) toast(r.msg);
      };
      const dl = el('button', 'ibtn');
      dl.innerHTML = `<span class="ic">${icon('trash')}</span>`;
      dl.title = 'Delete plate (and its objects)';
      dl.onclick = async (e) => {
        e.stopPropagation();
        if (on.length && !confirm(`Delete plate ${p} with ${count(on.length, 'object')}?`)) return;
        const cur = curPlate,
          r = await op({op: 'del_plate', plate: p});
        if (!r) return;
        setPlate(Math.min(cur > p ? cur - 1 : cur, S.plates)); // the plates behind it move up
        toast(r.msg);
      };
      h.append(ar, dl);
      h.onclick = () => setPlate(p);
      L.append(h);
      if (!on.length) L.append(el('div', 'empty sm', 'Empty — drag objects here or add with +'));
    }
    objRows(L, on);
  }
  const bar = el('div', 'plbar'),
    np = el('button', 'btn2'),
    aa = el('button', 'btn2');
  np.innerHTML = `<span class="ic">${icon('plus')}</span>Plate`;
  np.onclick = async () => {
    const r = await op({op: 'add_plate'});
    if (!r) return;
    toast(r.msg);
    setPlate(S.plates);
  };
  aa.innerHTML = `<span class="ic">${icon('grid')}</span>Arrange all plates`;
  aa.title = 'Repack every object onto as few plates as possible';
  aa.onclick = async () => {
    const r = await op({op: 'arrange', all: true});
    if (r) toast(r.msg);
  };
  const gl = el('label', 'gap', 'Gap'),
    gs = el('select');
  gs.title = 'Space between objects when arranging (the prime tower always keeps at least 6 mm)';
  for (const v of [...new Set([1, 2, 3, 4, 5, 6, 8, 10, 15, 20, S.gap])].sort((a, b) => a - b))
    gs.add(new Option(`${v} mm`, v, false, v === S.gap));
  gs.onchange = async () => {
    const r = await op({op: 'set_gap', gap: +gs.value});
    if (r) toast(r.msg);
  };
  gl.append(gs);
  bar.append(np, aa, gl);
  L.append(bar);
}
function objRows(L, list) {
  for (const o of list) {
    const multi = o.parts.length > 1,
      e0 = o.parts[0].extruder,
      same = o.parts.every((p) => p.extruder === e0);
    const r = el('div', 'orow' + (selected === o ? ' on' : ''));
    const ex = el('button', 'exp' + (open.has(o.id) ? ' open' : ''));
    ex.innerHTML = multi ? icon('chev').replace('M6 9l6 6 6-6', 'M9 6l6 6-6 6') : '';
    ex.onclick = (e) => {
      e.stopPropagation();
      if (multi) {
        open.has(o.id) ? open.delete(o.id) : open.add(o.id);
        objList();
      }
    };
    const sb = el('button', 'ibtn');
    sb.innerHTML = `<span class="ic">${icon('sliders')}</span>`;
    sb.title = 'Settings';
    sb.onclick = (e) => {
      e.stopPropagation();
      selected = o;
      refresh();
      objectModal(o);
    };
    const nm = el('span', 'n', o.name + (o.cfg && Object.keys(o.cfg).length ? ' •' : ''));
    if (o.lock) {
      const lk = el('button', 'ptype lock');
      lk.innerHTML = icon('lock').replace('<svg', '<svg width="11" height="11" style="vertical-align:-1px"');
      lk.append(' ' + o.lock.by);
      lk.title = 'Checked out — edits are blocked until it is checked in or released. Tap to release it';
      lk.onclick = async (e) => {
        e.stopPropagation();
        if (!confirm(`${o.lock.by} is working on ${o.name}. Release it? What it does with it from now on is lost.`))
          return;
        const r = await op({op: 'release', id: o.id, force: true});
        if (r) toast(r.msg);
      };
      nm.prepend(lk);
    }
    r.append(
      ex,
      nm,
      sb,
      chip(same ? e0 : 0, (k) => op({op: 'set_ext', id: o.id, ext: k}), same ? null : o.parts.map((p) => p.extruder))
    );
    r.onclick = () => {
      selected = selected === o && !selPart ? null : o;
      selPart = null;
      refresh();
    };
    L.append(r);
    if (multi && open.has(o.id))
      o.parts.forEach((p, i) => {
        const pr = el('div', 'orow part' + (selPart?.id === o.id && selPart.i === i && selected === o ? ' on' : '')),
          nm = el('span', 'n', p.name + (Object.keys(p.cfg || {}).length ? ' •' : ''));
        if (p.type !== 'normal_part') nm.prepend(el('span', 'ptype ' + p.type, PTYPE[p.type]));
        const del = el('button', 'ibtn');
        del.innerHTML = `<span class="ic">${icon('trash')}</span>`;
        del.title = 'Remove part';
        del.onclick = async (e) => {
          e.stopPropagation();
          const r = await op({op: 'del_part', id: o.id, part: i});
          if (r) toast(r.msg);
        };
        const st = el('button', 'ibtn');
        st.innerHTML = `<span class="ic">${icon('sliders')}</span>`;
        st.title = 'Part settings';
        st.onclick = (e) => {
          e.stopPropagation();
          partModal(o, i);
        };
        pr.append(
          nm,
          st,
          del,
          ...(['negative_part', 'support_blocker', 'support_enforcer'].includes(p.type)
            ? []
            : [chip(p.extruder, (k) => op({op: 'set_ext', id: o.id, part: i, ext: k}), null, o.id)])
        );
        pr.onclick = () => {
          // pick this volume: the gizmo now moves / rotates / scales only it
          const on = selPart?.id === o.id && selPart.i === i && selected === o;
          selected = o;
          selPart = on ? null : {id: o.id, i};
          refresh();
        };
        L.append(pr);
      });
  }
}

let PR = null; // last printer status
async function loadPrinter() {
  PR = await req('/api/printer');
  filTab();
}
// ---- Monitor: camera (~1 fps) + printer status, as a modal or pinned as a small floating window
// camera polls only while its <img> is on the page and the page is visible; the server keeps the U1 camera awake
function camView() {
  const im = el('img', 'cam');
  let busy = false,
    n = 0;
  const tick = () => {
    if (!im.isConnected) return n++ > 3 ? clearInterval(iv) : 0; // not attached yet on the first ticks
    if (busy || document.hidden || !im.getClientRects().length) return; // closed modal = not rendered
    busy = true;
    im.onload = im.onerror = () => {
      busy = false;
    };
    im.src = '/api/printer/camera.jpg?' + Date.now();
  };
  const iv = setInterval(tick, 1000);
  return im;
}
const TNAME = {
  extruder: 'T1',
  extruder1: 'T2',
  extruder2: 'T3',
  extruder3: 'T4',
  heater_bed: 'Bed',
  chamber: 'Chamber',
};
// "2h 21m left · done 14:52" — day named when it's not today ("tomorrow 02:10", "Thu 09:30")
function eta(s, full) {
  const min = Math.round(s / 60),
    h = Math.floor(min / 60),
    m = min % 60,
    left = h ? `${h}h ${m}m` : `${m}m`;
  const t = new Date(Date.now() + s * 1000),
    now = new Date(),
    hm = t.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
  const days = Math.round((new Date(t).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 864e5);
  const when =
    days === 0 ? hm : days === 1 ? `tomorrow ${hm}` : `${t.toLocaleDateString([], {weekday: 'short'})} ${hm}`;
  return full ? `${left} left · done ${when}` : `${left} · ${when}`;
}
// " · layer 3/120"; nothing before the first layer is reported
const layerOf = (p, word = 'layer ') => (p.layer?.[0] == null ? '' : ` · ${word}${p.layer[0]}/${p.layer[1] ?? '?'}`);
function monStatus(full) {
  // refreshes itself every 5 s while on the page
  const box = el('div', 'mon');
  let n = 0;
  const draw = (p) => {
    box.innerHTML = '';
    if (p.error) return box.append(el('small', 'mut', p.error));
    const busy = p.state === 'printing' || p.state === 'paused';
    box.append(
      el(
        'div',
        'mst',
        !busy ? p.state : full ? `${p.state} · ${p.progress} %${layerOf(p)}` : `${p.progress} %${layerOf(p, '')}`
      )
    );
    if (busy && p.remaining_s != null) box.append(el('div', full ? 'meta' : 'meta sm', eta(p.remaining_s, full)));
    if (busy) {
      const b = el('div', 'mbar'),
        i = el('i');
      i.style.width = p.progress + '%';
      b.append(i);
      box.append(b);
      if (full) box.append(el('small', 'mut', p.file));
    }
    if (!full) return;
    const t = el('div', 'mtemps');
    for (const [k, v] of Object.entries(p.temps || {})) t.append(el('span', '', `${TNAME[k] || k} ${v}°`));
    box.append(t);
    const f = el('div', 'mfil');
    for (const x of p.filaments || []) {
      const s = el('span', 'tile', x.filament);
      s.style.background = x.colour;
      s.style.color = ink(x.colour);
      s.title = `${x.vendor} ${x.type} ${x.sub_type}`;
      if (!x.loaded) s.style.opacity = 0.35;
      f.append(s);
    }
    box.append(f);
  };
  const tick = async () => {
    if (!box.isConnected) {
      if (n++ > 3) clearInterval(iv);
      return;
    }
    if (document.hidden || !box.getClientRects().length) return;
    draw((PR = await req('/api/printer')));
  };
  const iv = setInterval(tick, 5000);
  setTimeout(tick, 50);
  box.append(el('small', 'mut', 'Checking…'));
  return box;
}
function openMonitor() {
  const b = el('div'),
    pin = el('button', 'btn2 full');
  pin.innerHTML = `<span class="ic">${icon('pin')}</span>Pin as a small window`;
  pin.onclick = () => {
    localStorage.monPin = '1';
    closeModal();
    drawPip();
  };
  b.append(camView(), monStatus(true), pin);
  modal('Monitor', b);
}
function drawPip() {
  $('pip')?.remove();
  if (localStorage.monPin !== '1') return;
  const p = el('div', 'glass');
  p.id = 'pip';
  const x = el('button', 'ibtn');
  x.innerHTML = icon('x');
  x.title = 'Unpin';
  x.onclick = (e) => {
    e.stopPropagation();
    localStorage.monPin = '';
    p.remove();
  };
  p.append(camView(), monStatus(false), x);
  p.onclick = openMonitor;
  document.body.append(p);
}
$('monBtn').onclick = openMonitor;
drawPip();
function printerCard() {
  const c = el('div', 'card'),
    h = el('div', 'ct');
  h.innerHTML = `<span class="ic" style="vertical-align:-4px">${icon('printer')}</span> Printer`;
  c.append(h);
  if (!PR) {
    c.append(el('small', 'mut', 'Checking…'));
    return c;
  }
  if (PR.error) {
    c.append(el('small', 'mut', PR.error));
    return c;
  }
  const st = el('div', 'mut');
  st.style.marginBottom = '6px';
  st.textContent =
    PR.state === 'printing' || PR.state === 'paused'
      ? `${PR.state} · ${PR.file} · ${PR.progress} %${layerOf(PR)}`
      : `${PR.state} · ${PR.host}`;
  c.append(st);
  PR.filaments.forEach((f) => {
    const r = el('div', 'frow'),
      t = el('span', 'tile', f.filament);
    t.style.background = f.colour;
    t.style.color = ink(f.colour);
    const same = S.filaments[f.filament - 1]?.colour.toUpperCase() === f.colour.toUpperCase();
    r.append(
      t,
      el('span', 'n', `${f.vendor} ${f.type} ${f.sub_type}`.trim() + (f.loaded ? '' : ' (empty)')),
      el('small', '', same ? '✓ in project' : f.colour)
    );
    c.append(r);
  });
  const differ = PR.filaments.some((f) => S.filaments[f.filament - 1]?.colour.toUpperCase() !== f.colour.toUpperCase());
  if (differ) c.append(el('small', 'mut', 'The project uses other colours than the printer has loaded.'));
  const b = el('button', 'btn2 full');
  b.innerHTML = `<span class="ic">${icon('printer')}</span>Map colours to the printer…`;
  b.onclick = () => colourMapDialog('printer');
  c.append(b);
  return c;
}
const deClass = (d) => (d < 5 ? 'good' : d < 12 ? 'ok' : 'bad');
const optLabel = (o) =>
  o.kind === 'phys'
    ? `Filament ${o.ext}`
    : o.gradient
      ? `Fade ${o.ids.join('+')} · ${o.gradient.join('→')} % up`
      : `Mix ${o.ids.join('+')} · ${o.weights.join('/')} %`;
async function colourMapDialog(source) {
  toast('Matching colours…');
  let r = await busy(req('/api/colours/plan?source=' + source));
  if (r.error && source === 'printer') {
    toast(`${r.error} — matching to the project filaments`, true);
    source = 'project';
    r = await call('/api/colours/plan?source=project');
    if (!r) return;
  } else if (r.error) return toast(r.error, true);
  else $('toast').hidden = true;
  const box = el('div'),
    choice = {};
  box.append(
    el(
      'small',
      'mut',
      `Each colour of the model gets the closest ${source === 'printer' ? 'loaded filament' : 'filament'} — or a Full Spectrum mix when no filament is close. ΔE: under 5 looks the same, over 12 is clearly different. Tap a row to pick something else.`
    )
  );
  const pal = el('div', 'maprow');
  pal.append(el('span', 'mut', 'Target:'));
  r.filaments.forEach((f, i) => {
    const t = el('span', 'tile sm', i + 1);
    t.style.background = f.colour;
    t.style.color = ink(f.colour);
    if (f.loaded === false) {
      t.style.opacity = 0.35;
      t.title = 'Empty slot, not used';
    }
    pal.append(t);
  });
  box.append(pal);
  for (const t of r.targets) {
    choice[t.id] = t.best;
    const row = el('div', 'maprow click'),
      from = el('span', 'tile', t.id);
    from.style.background = t.colour;
    from.style.color = ink(t.colour);
    const info = el('span', 'n');
    two(info, t.colour, [t.parts && count(t.parts, 'part'), t.painted && 'painted'].filter(Boolean).join(' · '));
    const to = el('span', 'tile'),
      lab = el('span', 'n'),
      de = el('span', 'de');
    const show = (o) => {
      to.style.background = o.colour;
      to.textContent = o.kind === 'phys' ? o.ext : 'M';
      to.style.color = ink(o.colour);
      two(lab, optLabel(o), o.colour);
      de.textContent = `ΔE ${o.de}`;
      de.className = 'de ' + deClass(o.de);
    };
    show(t.best);
    const opts = el('div', 'mapopts');
    opts.hidden = true;
    for (const o of t.options) {
      const b = el('button', 'opt'),
        sw = el('span', 'tile sm');
      sw.style.background = o.colour;
      b.append(
        sw,
        el('span', 'n', optLabel(o)),
        Object.assign(el('span', 'de ' + deClass(o.de)), {textContent: `ΔE ${o.de}`})
      );
      b.onclick = (e) => {
        e.stopPropagation();
        choice[t.id] = o;
        show(o);
        opts.hidden = true;
      };
      opts.append(b);
    }
    row.append(from, info, el('span', 'arrow', '→'), to, lab, de);
    row.onclick = () => (opts.hidden = !opts.hidden);
    box.append(row, opts);
  }
  if (!r.targets.length) box.append(el('div', 'empty', 'No coloured objects in the project.'));
  const cancel = el('button', 'btn2', 'Cancel'),
    ok = el('button', 'primary', 'Apply');
  cancel.onclick = closeModal;
  ok.onclick = async () => {
    // the palette this plan was made for, not what the printer has loaded by now
    const res = await op({op: 'apply_colour_map', filaments: r.filaments, map: choice});
    if (res) {
      closeModal();
      toast(res.msg);
    }
  };
  modal('Map colours', box, [cancel, ok]);
}
let FILPRESETS = null;
const FILFIELDS = [
  // [key, label, unit] — editable per filament slot (all flow variants get the value)
  ['nozzle_temperature', 'Nozzle', '°C'],
  ['hot_plate_temp', 'Bed', '°C'],
  ['filament_max_volumetric_speed', 'Max flow', 'mm³/s'],
  ['filament_flow_ratio', 'Flow ratio', ''],
  ['filament_retraction_length', 'Retraction', 'mm'],
  ['filament_retraction_speed', 'Retraction speed', 'mm/s'],
  ['fan_min_speed', 'Fan min', '%'],
  ['fan_max_speed', 'Fan max', '%'],
];
const FILNIL = ['filament_retraction_length', 'filament_retraction_speed']; // may be 'nil' = the printer's own value
const dec = (s) => s.trim().replace(',', '.'); // a typed decimal comma
// arrow up / down in a number field: one more or less. type=number does it by itself, but refuses the comma
addEventListener('keydown', (e) => {
  const i = e.target,
    d = {ArrowUp: 1, ArrowDown: -1}[e.key];
  if (!d || i.inputMode !== 'decimal' || i.type !== 'text' || !i.value.trim() || isNaN(dec(i.value))) return;
  e.preventDefault();
  i.value = +(+dec(i.value) + d).toFixed(4);
  for (const t of ['input', 'change']) i.dispatchEvent(new Event(t, {bubbles: true}));
});
async function filamentModal(i) {
  FILPRESETS = await call('/api/filaments');
  if (!FILPRESETS) return;
  const f = S.filaments[i],
    box = el('div', 'form'),
    cur = f.vals || {},
    val = (v) => (v == null || v === 'nil' ? '' : String(v));
  const ps = el('select'),
    byType = {};
  for (const [n, v] of Object.entries(FILPRESETS))
    (byType[v.user ? '★ My presets' : v.filament_type[0]] ??= []).push(n);
  for (const t of Object.keys(byType).sort()) {
    const g = document.createElement('optgroup');
    g.label = t;
    for (const n of byType[t]) g.append(new Option(n.replace(/ @U1( 0\.4 nozzle)?$/, ''), n));
    ps.append(g);
  }
  if (!FILPRESETS[f.preset]) ps.prepend(new Option(`${f.preset || f.type} (from the project)`, ''));
  ps.value = FILPRESETS[f.preset] ? f.preset : '';
  const row = (label, input) => {
    const r = el('label', 'frm');
    r.append(el('span', '', label), input);
    box.append(r);
    return input;
  };
  const col = row('Colour', Object.assign(el('input'), {type: 'color', value: f.colour.toLowerCase()}));
  row('Preset', ps);
  const inp = {};
  for (const [k, l, u] of FILFIELDS)
    inp[k] = row(
      l + (u ? ` (${u})` : ''),
      Object.assign(el('input'), {
        type: 'text',
        inputMode: 'decimal',
        value: val(cur[k]),
        placeholder: FILNIL.includes(k) ? 'printer default' : '',
      })
    );
  ps.onchange = () => {
    const p = FILPRESETS[ps.value]; // none: back to the project's own
    for (const [k] of FILFIELDS) inp[k].value = val(p ? p[k]?.[0] : cur[k]);
  };
  const foot = [],
    save = el('button', 'btn2', 'Save as my preset…'),
    ok = el('button', 'primary', 'Apply');
  // all changes in one op = one undo step; true when there are none
  async function apply() {
    const preset = ps.value && ps.value !== f.preset ? ps.value : null, // a newly picked preset brings its values along
      values = {};
    for (const [k, l] of FILFIELDS) {
      const v = dec(inp[k].value);
      if (v === val(preset ? FILPRESETS[preset][k]?.[0] : cur[k])) continue;
      if (v === '' ? !FILNIL.includes(k) : isNaN(v)) {
        toast(`${l}: enter a number`, true);
        inp[k].focus();
        return null;
      }
      values[k] = v || 'nil';
    }
    if (values.nozzle_temperature) values.nozzle_temperature_initial_layer = values.nozzle_temperature;
    const ch = {
      ...(col.value.toUpperCase() !== f.colour.toUpperCase() && {colour: col.value}),
      ...(preset && {preset}),
      ...(Object.keys(values).length && {values}),
    };
    return !Object.keys(ch).length || op({op: 'set_filament', filament: i + 1, ...ch});
  }
  ok.onclick = async () => {
    const r = await apply();
    if (!r) return;
    closeModal();
    if (r !== true) toast(`Filament ${i + 1} updated`);
  };
  save.onclick = async () => {
    const n = prompt(
      'Name for your filament preset',
      (ps.value || f.preset || f.type).replace(/ @U1.*$/, '') + ' (mine)'
    );
    if (!n || !(await apply())) return;
    const r = await postJ('/api/filaments/save', {filament: i + 1, name: n});
    if (r) {
      closeModal();
      toast(`Saved "${n}" — pick it for any slot`);
    }
  };
  if (FILPRESETS[ps.value]?.user) {
    const del = el('button', 'btn2', 'Delete preset');
    del.onclick = async () => {
      if (confirm(`Delete your preset "${ps.value}"? (the project keeps its values)`)) {
        if (await postJ('/api/filaments/delete', {name: ps.value})) closeModal();
      }
    };
    foot.push(del);
  }
  foot.push(save, ok);
  modal(`Filament ${i + 1}`, box, foot);
}
// the mix being put together: {comps: [[filament, %], ...], fade, top: % of the first one at the top}; survives redraws
let newMix = null;
function filTab() {
  const F = $('tab-fil');
  if (!S || (F.contains(document.activeElement) && document.activeElement.matches('input:not([type=checkbox]),select')))
    return; // only while typing
  F.innerHTML = '';
  F.append(printerCard());
  const c1 = el('div', 'card');
  c1.append(el('div', 'ct', 'Filaments'));
  S.filaments.forEach((f, i) => {
    const r = el('button', 'frow tap'),
      t = el('span', 'tile', i + 1);
    t.style.background = f.colour;
    t.style.color = ink(f.colour);
    const nm = el('span', 'n');
    nm.append(f.type, el('small', 'mut', ' ' + (f.preset || '').replace(/ @U1.*$/, '')));
    r.append(t, nm, el('small', '', `${f.nozzle || '?'}° / ${f.bed || '?'}°`));
    r.title = 'Filament preset and temperatures';
    r.onclick = () => filamentModal(i);
    c1.append(r);
  });
  const cnt = el('div', 'mfoot');
  for (const [lbl, d] of [
    ['− Remove last', -1],
    ['+ Add filament', 1],
  ]) {
    const b = el('button', 'btn2', lbl);
    b.disabled = mix.length > 0 || (d > 0 ? nPhys() >= 4 : nPhys() <= 1); // a foreign project can have more than 4
    if (mix.length) b.title = 'Remove the mixed colours first';
    b.onclick = () => op({op: 'set_filament_count', count: nPhys() + d});
    cnt.append(b);
  }
  c1.append(cnt);
  c1.append(
    el(
      'small',
      'mut',
      'Tap a filament to pick its colour, Orca preset (PLA, PETG, TPU…) or temperatures. “Map colours to the printer” above takes over the loaded spools with their presets.'
    )
  );
  F.append(c1);
  const c2 = el('div', 'card');
  c2.append(el('div', 'ct', 'Mixed colours'));
  if (!mix.length)
    c2.append(el('small', 'mut', 'None yet. Snapmaker Full Spectrum alternates 2–4 filaments layer by layer.'));
  const pal = el('div', 'pal');
  c2.append(el('div', 'sub', 'Mixable from your filaments — tap to add'), pal);
  req('/api/colours/palette').then(
    (list) =>
      !list.error &&
      list.forEach((m) => {
        const b = el('button');
        b.style.background = m.colour;
        b.title = `${m.ids.join('+')} · ${m.weights.join('/')} %`;
        if (m.ids.length > 2) b.classList.add('tri');
        if (mix.some((x) => sameRecipe(x, m.ids, m.weights))) {
          b.textContent = '✓';
          b.style.color = ink(m.colour);
          b.title += ' (added)';
        }
        b.onclick = async () => {
          const r = await op({op: 'mix_add', ids: m.ids, weights: m.weights});
          if (r) toast(r.msg);
        };
        pal.append(b);
      })
  );
  mix.forEach((m, k) => {
    const id = nPhys() + k + 1,
      r = el('div', 'frow'),
      t = el('span', 'tile', id);
    t.style.background = chipBg(id);
    t.style.color = '#fff';
    t.style.textShadow = '0 1px 2px #000';
    const del = el('button', 'ibtn');
    del.innerHTML = `<span class="ic">${icon('trash')}</span>`;
    del.onclick = () => op({op: 'mix_del', index: k});
    const share = m.grad ? `${m.grad[0]} → ${m.grad[1]} % up` : `${m.weights.join(' / ')} %`;
    r.append(t, el('span', 'n', m.ids.join(' + ')), el('small', '', share), del);
    c2.append(r);
  });
  // new mix: 2-4 components with weights
  const ed = el('div', 'mixed');
  c2.append(el('div', 'sub', 'New mix'), ed);
  if (!newMix || newMix.comps.some(([id]) => id > nPhys()))
    newMix = {
      comps: [
        [1, 50],
        [Math.min(3, nPhys()), 50],
      ],
      fade: false,
      top: 10,
    };
  const N = newMix,
    comps = N.comps;
  let grad = null; // [A % at the bottom, A % at the top] — 2 components only
  const gl = el('label', 'mut'),
    gc = Object.assign(el('input'), {type: 'checkbox'}),
    ge = Object.assign(el('input'), {type: 'number', min: 1, max: 99, step: 5, value: N.top, inputMode: 'numeric'});
  gc.checked = N.fade;
  gl.append(gc, ' Fade with height: first % at the bottom → ', ge, ' % at the top');
  ge.oninput = () => {
    N.top = +ge.value;
    upd();
  };
  gc.onchange = () => {
    N.fade = gc.checked;
    if (N.fade) {
      // full swing by default (90 -> 10); Orca clamps further (sublayer >= 0.04 mm: 80 -> 20 % at 0.2 mm layers)
      comps[0][1] = 90;
      comps[1][1] = 10;
      ge.value = N.top = 10;
    }
    draw();
  };
  const prev = el('div', 'frow'),
    pt = el('span', 'tile'),
    pl = el('small', 'n');
  const add = el('button', 'btn2 full');
  add.innerHTML = `<span class="ic">${icon('plus')}</span>Add mix`;
  function draw() {
    ed.innerHTML = '';
    if (comps.length !== 2) N.fade = gc.checked = false;
    comps.forEach((cw, i) => {
      const row = el('div', 'fields'),
        s = el('select');
      for (let k = 1; k <= nPhys(); k++) s.add(new Option(`${k} · ${S.filaments[k - 1].type}`, k));
      s.value = cw[0];
      const sw = el('span', 'tile sm');
      sw.style.background = fcol(cw[0]);
      const w = Object.assign(el('input'), {
        type: 'number',
        min: 1,
        max: 100,
        step: 5,
        value: cw[1],
        inputMode: 'numeric',
      });
      s.onchange = () => {
        cw[0] = +s.value;
        sw.style.background = fcol(cw[0]);
        upd();
      };
      w.oninput = () => {
        cw[1] = Math.max(0, +w.value || 0);
        if (N.fade) comps[1][1] = 100 - cw[1];
        upd();
      };
      if (N.fade && i) row.append(sw, s, el('span', 'mut', 'the rest'));
      else row.append(sw, s, w, el('span', 'mut', '%'));
      if (comps.length > 2) {
        const x = el('button', 'ibtn');
        x.innerHTML = `<span class="ic">${icon('x')}</span>`;
        x.onclick = () => {
          comps.splice(i, 1);
          draw();
        };
        row.append(x);
      }
      ed.append(row);
    });
    if (comps.length < Math.min(4, nPhys())) {
      const more = el('button', 'btn2');
      more.innerHTML = `<span class="ic">${icon('plus')}</span>Component`;
      more.onclick = () => {
        const free = [...Array(nPhys()).keys()].map((k) => k + 1).find((k) => !comps.some((c) => c[0] === k));
        comps.push([free, 20]);
        draw();
      };
      ed.append(more);
    }
    gl.hidden = comps.length !== 2;
    upd();
  }
  function upd() {
    grad = N.fade ? [comps[0][1], N.top] : null;
    const ids = comps.map((c) => c[0]),
      ws = comps.map((c) => c[1]),
      tot = ws.reduce((p, q) => p + q, 0) || 1,
      dup = new Set(ids).size !== ids.length;
    pt.style.background = dup
      ? 'transparent'
      : grad
        ? `linear-gradient(0deg, ${fcol(ids[0])}, ${fcol(ids[1])})`
        : blendMulti(ids, ws);
    pl.textContent = dup
      ? 'Pick different filaments'
      : grad
        ? `${ids[0]} ${grad[0]} % → ${grad[1]} % going up`
        : comps.map((c) => `${Math.round((100 * c[1]) / tot)} % ${c[0]}`).join(' · ');
    add.disabled =
      dup || ws.some((x) => x <= 0) || (grad && (Math.abs(grad[0] - grad[1]) < 5 || grad.some((x) => x < 1 || x > 99)));
  }
  add.onclick = async () => {
    const r = await op({
      op: 'mix_add',
      ids: comps.map((c) => c[0]),
      weights: comps.map((c) => c[1]),
      ...(grad ? {gradient: grad} : {}),
    });
    if (!r) return;
    toast(r.msg);
    newMix = null;
    filTab();
  };
  prev.append(pt, pl);
  draw();
  c2.append(gl, prev, add);
  F.append(c2);
}

// ---------- print settings (schema.json generated from the Orca source: pages > groups > options)
let SCHEMA = null;
req('schema.json').then((s) => {
  if (!s.error) SCHEMA = s;
  if (S) globalSettings();
});
const strip = (v) => (v == null ? '' : String(v).replace(/%$/, ''));
const numeric = (o) => ['Int', 'Float', 'Percent', 'FloatOrPercent'].includes(o.type);
const isNum = (o, v) => /^-?(\d+\.?\d*|\.\d+)$/.test(o.type === 'FloatOrPercent' ? strip(v) : v);

// The control of one setting: {el, show(own, inherited), read(), bad()}. own = its own value or null; in the form of an
// object or part (sub) null = inherited
function settingControl(o, sub) {
  if (o.type === 'Bool') {
    const t = el('button', 'sw2');
    t.type = 'button';
    let v = null;
    const draw = (inh) => t.classList.toggle('on', (v ?? inh) === '1');
    t.onclick = () => {
      v = t.classList.contains('on') ? '0' : '1';
      draw();
      t.dispatchEvent(new Event('change', {bubbles: true})); // a button fires no change
    };
    return {el: t, show: (own, inh) => draw(((v = own ?? null), inh)), read: () => v, bad: () => false};
  }
  if (o.enum) {
    // Enum = one of the list; the other types take any number too, the list is only a suggestion
    const s = el('select'),
      OTHER = '\0';
    let last = '';
    if (sub) s.add(new Option('', ''));
    for (const [v, l] of o.enum) s.add(new Option(l, v));
    if (o.type !== 'Enum') s.add(new Option('Other value…', OTHER));
    const set = (v) => {
      if (v !== '' && ![...s.options].some((x) => x.value === v))
        s.add(new Option(v, v), o.type === 'Enum' ? null : s.options[s.length - 1]);
      s.value = last = v;
    };
    s.onchange = (e) => {
      if (s.value !== OTHER) return (last = s.value);
      const v = dec(prompt(o.label + (o.side ? ` (${o.side})` : ''), last) || '');
      if (isNum(o, v)) return set(v);
      e.stopPropagation(); // cancelled: nothing changed
      if (v) toast(`${o.label}: enter a number`, true);
      set(last);
    };
    return {
      el: s,
      show: (own, inh) => {
        if (sub) s.options[0].textContent = `↳ ${(o.enum.find((e) => e[0] === inh) || [null, inh ?? 'default'])[1]}`;
        set(own ?? '');
      },
      read: () => s.value || null,
      bad: () => false,
    };
  }
  const i = el('input'),
    w = el('span', 'inp'),
    pct = o.type === 'Percent',
    side = pct ? '%' : o.side;
  i.type = 'text'; // not number: Chrome drops a typed comma there unless its language is Czech, 0,28 became 028
  if (['Int', 'Float', 'Percent'].includes(o.type)) i.inputMode = 'decimal';
  w.append(i);
  if (side && !sub) w.append(el('em', '', side));
  const read = () => {
    const v = numeric(o) ? dec(i.value) : i.value;
    return v === '' ? (o.type === 'String' && !sub ? '' : null) : pct ? v + '%' : v;
  };
  return {
    el: w,
    show: (own, inh) => {
      const v = pct ? strip(own) : (own ?? ''); // FloatOrPercent keeps its '%'
      if (i.value !== v) i.value = v; // the caret stays when nothing changes
      if (sub) i.placeholder = (pct ? strip(inh) : (inh ?? '')) + (side ? ' ' + side : '');
    },
    read,
    bad: () => numeric(o) && i.value.trim() !== '' && !isNum(o, dec(i.value)),
  };
}

let showChg = false; // shared by the project form and the dialogs
// values: the own values; base: the inherited ones (dialog of an object or part: changes() on Apply), null for the form of
// the project: there every change goes to save(key, value) at once and update() takes over the values from the server
function settingsForm(values, base, save) {
  const box = el('div', 'form'),
    rows = [],
    pages = [];
  const search = el('input', 'search');
  search.placeholder = 'Search settings…';
  search.type = 'search';
  let showAdv = true;
  const advT = el('button', 'sw2 on');
  advT.type = 'button';
  advT.onclick = () => {
    showAdv = !showAdv;
    advT.classList.toggle('on', showAdv);
    filter();
  };
  const chgT = el('button', 'sw2');
  chgT.type = 'button';
  chgT.onclick = () => {
    showChg = !showChg;
    filter();
  };
  const tools = el('div', 'ftools');
  tools.append(search, el('span', 'mut', 'Show advanced'), advT, el('span', 'mut', 'Show changed'), chgT);
  box.append(tools);
  for (const pg of SCHEMA.pages) {
    const det = el('details', 'pg'),
      sum = el('summary'),
      cnt = el('span', 'cnt'),
      mine = [];
    sum.append(el('span', '', pg.name), cnt);
    det.append(sum);
    for (const gr of pg.groups) {
      const keys = gr.opts.filter((k) => !base || SCHEMA.opts[k].obj);
      if (!keys.length) continue;
      const grp = el('div', 'grp');
      grp.append(el('div', 'sub', gr.name));
      det.append(grp);
      for (const k of keys) {
        const o = SCHEMA.opts[k],
          ctl = settingControl(o, !!base),
          row = el('div', 'frm'),
          lab = el('span', 'lab'),
          meta = el('span', 'meta'),
          info = el('button', 'info', 'i'),
          r = {k, ctl, el: row, adv: o.adv, q: [o.label, k, pg.name, gr.name].join(' ').toLowerCase(), busy: 0};
        row.dataset.k = k;
        meta.append(el('span', 'badge ' + (o.adv ? 'adv' : 'basic'), o.adv ? 'Advanced' : 'Basic'), el('code'));
        meta.lastChild.innerHTML = k.replaceAll('_', '_<wbr>'); // a long key breaks between its words
        info.type = 'button';
        info.title = 'Help';
        info.onclick = (e) => {
          e.preventDefault();
          row.classList.toggle('tipo');
        };
        lab.append(el('span', 'lt', o.label), meta);
        if (!base) {
          r.rst = el('button', 'rst', '↺');
          r.rst.type = 'button';
          r.rst.onclick = () => send(r, S.profile_ov?.[k] ?? S.settings[k] ?? null);
          lab.append(r.rst);
        }
        row.append(info, lab, ctl.el, el('div', 'tip', o.tip || 'No description in Orca.'));
        row.addEventListener('change', () => (base ? marks() : commit(r)));
        // typed and put back to what it was: no change event, but the server may have another value by now
        if (!base) row.addEventListener('focusout', () => !r.busy && ctl.read() === r.was && show(r));
        grp.append(row);
        rows.push(r);
        mine.push(r);
      }
    }
    if (mine.length) box.append(det);
    pages.push({det, cnt, rows: mine});
  }
  function show(r) {
    r.ctl.show(values[r.k] == null ? null : String(values[r.k]), base?.[r.k]);
    r.was = r.ctl.read(); // the control differs from this = the user changed it
    r.el.classList.toggle('unset', !base && values[r.k] == null); // key missing in a project of an older Orca
  }
  async function commit(r) {
    const v = r.ctl.read();
    if (r.ctl.bad()) toast(`${SCHEMA.opts[r.k].label}: enter a number`, true);
    if (r.ctl.bad() || v == null)
      show(r); // a cleared number: back to the current value
    else if (v !== r.was) await send(r, v);
  }
  async function send(r, v) {
    r.was = v;
    r.busy++; // until the reply is on the screen, pushed states must not turn the control back
    await save(r.k, v);
    if (!--r.busy) show(r); // what the server made of it, or the old value when it refused
  }
  // "changed": project = differs from the applied profile (supports button, edits), object/part = has its own value
  function marks() {
    for (const r of rows) {
      r.chg = base ? r.ctl.read() != null : (S.overrides?.[r.k] ?? null) !== (S.profile_ov?.[r.k] ?? null);
      if (base) continue;
      r.el.classList.toggle('chg', r.chg);
      r.rst.hidden = !r.chg;
      r.rst.title = S.profile_ov?.[r.k] != null ? 'Back to the profile value' : 'Back to the project value';
    }
    for (const p of pages) p.cnt.textContent = p.rows.filter((r) => r.chg).length || '';
  }
  function update(v, all) {
    values = v;
    for (const r of rows) {
      // typed but not sent: a dialog keeps it for Apply (unless all are to be taken over), the project form while the cursor is there
      const own = r.ctl.read() !== r.was && (base || r.el.contains(document.activeElement));
      if (all || !(r.busy || own)) show(r);
    }
    marks();
    filter(false);
  }
  if (base) box.addEventListener('input', marks);
  rows.forEach(show);
  marks();
  search.oninput = filter;
  let before = null; // sections open before a search
  filter();
  function filter(open = true) {
    const q = search.value.trim().toLowerCase(),
      narrow = !!q || showChg;
    chgT.classList.toggle('on', showChg); // may have been changed in another form
    for (const r of rows) r.el.hidden = (q && !r.q.includes(q)) || (!showAdv && r.adv) || (showChg && !r.chg);
    box.querySelectorAll('.grp').forEach((g) => (g.hidden = !g.querySelector('.frm:not([hidden])')));
    if (open && narrow) before ??= pages.map((p) => p.det.open);
    pages.forEach((p, i) => {
      p.det.hidden = p.rows.every((r) => r.el.hidden);
      if (open && narrow) p.det.open = !p.det.hidden;
      else if (open && before) p.det.open = before[i];
    });
    if (!narrow) before = null;
  }
  return {
    el: box,
    update,
    // {key: value, null = inherit again} the user has changed; null when something typed is no number
    changes: () => {
      const wrong = rows.find((r) => r.ctl.bad());
      if (wrong) toast(`${SCHEMA.opts[wrong.k].label}: enter a number`, true);
      return wrong
        ? null
        : Object.fromEntries(rows.map((r) => [r.k, r.ctl.read(), r.was]).filter(([, v, was]) => v !== was));
    },
  };
}
let gform = null;
function globalSettings() {
  if (!SCHEMA) return;
  const vals = Object.assign({}, S.settings, S.overrides);
  if (gform) return gform.update(vals);
  gform = settingsForm(vals, null, (k, v) => op({op: 'set_global', settings: {[k]: v}}));
  $('gset').append(gform.el);
}
// ---------- profiles (global = Orca presets + saved ones; object = saved favourites, merged into the object)
let PROFS = null,
  profsRev; // the state's profiles_rev it belongs to
async function loadProfiles() {
  const rev = S?.profiles_rev,
    p = await req('/api/profiles');
  if (p.error) return; // tried again with the next state
  PROFS = p;
  profsRev = rev;
  profilesCard();
}
function profilesCard() {
  const box = $('profs');
  if (!box || !PROFS) return;
  box.innerHTML = '';
  // dropdown (Orca presets / saved), applied on change; saved ones can be deleted with the × next to it
  const row = el('div', 'profs'),
    sel = el('select'),
    grp = {Orca: [], '★ Saved': []};
  for (const p of PROFS.global) grp[p.builtin ? 'Orca' : '★ Saved'].push(p);
  sel.append(new Option('Choose a profile…', ''));
  for (const [label, list] of Object.entries(grp)) {
    if (!list.length) continue;
    const g = document.createElement('optgroup');
    g.label = label;
    for (const p of list) g.append(new Option(p.name, p.name));
    sel.append(g);
  }
  sel.value = PROFS.global.some((p) => p.name === S?.profile) ? S.profile : '';
  const mod = S?.profile_modified;
  if (mod) {
    // the dropdown only lists whole profiles: show the current one as modified instead of silently dropping it
    const o = sel.selectedOptions[0];
    if (o && o.value) o.textContent = o.value + ' (modified)';
    else {
      sel.options[0].textContent = 'Custom settings (modified)';
    }
    sel.classList.add('mod');
  }
  sel.onchange = async () => {
    const p = PROFS.global.find((q) => q.name === sel.value);
    if (!p) return profilesCard();
    const mine = Object.entries(S?.my_changes || {});
    if (!mine.length) {
      const r = await op({op: 'apply_profile', kind: 'global', name: p.name, user: !p.builtin});
      if (r) toast(r.msg);
      else profilesCard();
      return;
    }
    // your own changes ride on top of the new profile unless unticked
    const box = el('div', 'form'),
      checks = [];
    box.append(el('p', 'mut', `Keep your ${mine.length} change${mine.length > 1 ? 's' : ''} on top of "${p.name}"?`));
    for (const [k, v] of mine) {
      const row = el('label', 'frm'),
        c = el('input');
      c.type = 'checkbox';
      c.checked = true;
      checks.push([k, c]);
      row.append(el('span', '', `${SCHEMA?.opts?.[k]?.label || k} = ${v}`), c);
      box.append(row);
    }
    const cancel = el('button', 'btn2', 'Cancel'),
      ok = el('button', 'primary', 'Apply profile');
    cancel.onclick = closeModal;
    ok.onclick = async () => {
      const keep = checks.filter(([, c]) => c.checked).map(([k]) => k);
      const r = await op({op: 'apply_profile', kind: 'global', name: p.name, user: !p.builtin, keep});
      closeModal();
      if (r) toast(r.msg);
    };
    modal('Switch profile', box, [cancel, ok]);
    profilesCard(); // the dropdown shows the current profile until the new one is applied
  };
  row.append(sel);
  const cur = PROFS.global.find((p) => p.name === sel.value);
  if (cur && mod) {
    const rs = el('button', 'ibtn');
    rs.textContent = '↺';
    rs.title = 'Restore all values to the profile';
    rs.onclick = async () => {
      const r = await op({op: 'apply_profile', kind: 'global', name: cur.name, user: !cur.builtin});
      if (r) toast(r.msg);
    };
    row.append(rs);
  }
  if (cur && !cur.builtin) {
    const x = el('button', 'ibtn');
    x.innerHTML = `<span class="ic">${icon('trash')}</span>`;
    x.title = 'Delete this saved profile';
    x.onclick = async () => {
      if (!confirm(`Delete profile "${cur.name}"?`)) return;
      await postJ('/api/profiles/delete', {kind: 'global', name: cur.name});
      loadProfiles();
    };
    row.append(x);
  }
  const save = el('button', 'btn2 full');
  save.innerHTML = `<span class="ic">${icon('save')}</span>Save current settings as profile…`;
  save.onclick = async () => {
    const n = prompt('Profile name (colours / filament assignments are not saved)');
    if (!n) return;
    const r = await postJ('/api/profiles/save', {kind: 'global', name: n});
    if (r) {
      toast(r.msg);
      loadProfiles();
    }
  };
  box.append(
    row,
    el('small', 'mut', 'A profile replaces the project-level print settings. Filament colours and assignments stay.'),
    save
  );
}
// number field of a dialog. Text, not type=number: Chrome drops a typed comma there unless its language is Czech
function numField(label, v, above = -Infinity) {
  const i = el('input'),
    r = el('label', 'frm');
  i.inputMode = 'decimal';
  i.defaultValue = v;
  Object.assign(i, {label, above});
  r.append(el('span', '', label), i);
  return i;
}
// what was typed into it: null = nothing, the value stays exactly as it is
const typed = (i) => {
  const v = dec(i.value);
  return v === '' || i.value === i.defaultValue ? null : isFinite(v) ? +v : NaN;
};
function numsOk(fields) {
  const wrong = fields.find((i) => typed(i) !== null && !(typed(i) > i.above));
  if (wrong) toast(`${wrong.label}: enter a number${wrong.above === 0 ? ' above 0' : ''}`, true);
  return !wrong;
}
function objectModal(o) {
  const id = o.id, // o itself is replaced when the object gets a new shape
    box = el('div'),
    bb = bbox(o),
    c = bb.getCenter(new T.Vector3()).sub(plateOffset(o.plate)); // plate-local
  const eu = new T.Euler().setFromQuaternion(o.group.quaternion, 'ZYX'),
    r1 = (v) => String(Math.round(v * 10) / 10 || 0); // same convention as session.decompose (R = Rz·Ry·Rx)
  const tf = el('div', 'form');
  // a row per axis (three in one row did not fit a phone)
  const xyz = (name, vals, unit, above) =>
    vals.map((v, i) => {
      const n = numField(`${name} ${'XYZ'[i]} (${unit})`, r1(v), above);
      n.parentNode.classList.add('xyzr');
      tf.append(n.parentNode);
      return n;
    });
  const nm = el('input');
  nm.defaultValue = o.name;
  nm.style.textAlign = 'left';
  const nr = el('label', 'frm');
  nr.append(el('span', '', 'Name'), nm);
  tf.append(nr);
  const base = new T.Vector3()
      .setFromMatrixScale(o.group.matrix)
      .toArray()
      .map((v) => v * 100),
    P = xyz('Position', [c.x, c.y, bb.min.z], 'mm'),
    R = xyz('Rotation', [eu.x, eu.y, eu.z].map(T.MathUtils.radToDeg), '°'),
    K = xyz('Scale', base, '%', 0);
  P[2].title = 'Z = height of the bottom above the bed';
  // size along the object's own axes (like Scale) = unscaled extent of the printed volumes × scale; modifiers & co. don't count
  const lb = new T.Box3(),
    solid = o.parts.filter((p) => p.type === 'normal_part');
  (solid.length ? solid : o.parts).forEach(({mesh}) => {
    mesh.geometry.computeBoundingBox();
    lb.union(mesh.geometry.boundingBox.clone().applyMatrix4(mesh.matrix));
  });
  const L = lb.getSize(new T.Vector3()).toArray(),
    D = xyz(
      'Size',
      L.map((l, i) => (l * base[i]) / 100),
      'mm',
      0
    );
  D.forEach((n, i) => (n.disabled = !(L[i] > 1e-6))); // flat along this axis: no size to set
  const KU = el('input');
  KU.type = 'checkbox';
  KU.checked = new Set(K.map((n) => n.value)).size === 1; // uniform scaling: one field drives all three
  {
    const r = el('label', 'frm');
    r.append(el('span', '', 'Uniform scale'), KU);
    tf.append(r);
    KU.style.width = '22px';
  }
  // Scale and Size are linked both ways; with Uniform scale one field drives all three axes
  const cur = base.slice(); // current % per axis: uniform keeps the ratios of earlier per-axis edits
  const link = (src, i, pct) => {
    const back = src.value.trim() === ''; // cleared: as it was
    if (!back && !(pct > 0)) return;
    const f = pct / cur[i];
    for (let j = 0; j < 3; j++) {
      if (j !== i && !KU.checked) continue;
      const pj = (cur[j] = back ? base[j] : j === i ? pct : cur[j] * f);
      if (src !== K[j]) K[j].value = back ? K[j].defaultValue : String(+pj.toFixed(4));
      if (src !== D[j]) D[j].value = r1((L[j] * pj) / 100);
    }
  };
  K.forEach((n, i) => (n.oninput = () => link(n, i, +dec(n.value))));
  D.forEach((n, i) => (n.oninput = () => link(n, i, (+dec(n.value) / L[i]) * 100)));
  const PL = el('select');
  for (let p = 1; p <= (S.plates || 1); p++) PL.add(new Option(`Plate ${p}`, p));
  PL.add(new Option('New plate', S.plates + 1));
  let plate = o.plate;
  PL.value = plate;
  {
    const r = el('label', 'frm');
    r.append(el('span', '', 'Plate'), PL);
    tf.append(r);
  }
  const RL = el('select');
  for (const [v, l] of [
    ['', 'Normal object (printed)'],
    ['modifier_part', 'Modifier (own settings, region)'],
    ['negative_part', 'Negative volume (hole)'],
    ['support_blocker', 'Support blocker'],
    ['support_enforcer', 'Support enforcer'],
  ])
    RL.add(new Option(l, v));
  RL.value = o.role || '';
  RL.onchange = async () => {
    const r = await op({op: 'set_role', id, role: RL.value || null});
    if (r) toast(r.msg);
    else RL.value = byId(id)?.role || '';
  };
  {
    const r = el('label', 'frm');
    r.append(el('span', '', 'Acts as'), RL);
    tf.append(r);
  }
  const addc = el('div', 'form'),
    ad = el('div', 'fields');
  const kind = el('select');
  for (const [v, l] of [
    ['modifier', 'Modifier (own settings)'],
    ['negative', 'Negative volume (hole)'],
    ['part', 'Solid part'],
    ['support_enforcer', 'Support enforcer'],
    ['support_blocker', 'Support blocker'],
  ])
    kind.add(new Option(l, v));
  const shape = el('select');
  for (const v of ['box', 'cylinder', 'sphere']) shape.add(new Option(v[0].toUpperCase() + v.slice(1), v));
  ad.append(kind, shape);
  const sz = el('div', 'fields'),
    dims = ['X', 'Y', 'Z'].map((a) => {
      const i = numField(`${a} size`, '', 0);
      i.placeholder = `${a} size mm`;
      sz.append(i);
      return i;
    });
  const addB = el('button', 'btn2 full');
  addB.innerHTML = `<span class="ic">${icon('plus')}</span>Add to object`;
  addB.onclick = async () => {
    if (!numsOk(dims)) return;
    const t = dims.map(typed),
      ext = bbox(byId(id) || o)
        .getSize(new T.Vector3())
        .toArray(), // a size left empty gets the server's default
      size = t.some((v) => v) ? t.map((v, i) => v ?? Math.round(ext[i] * [6, 6, 5][i]) / 10) : undefined;
    const r = await op({op: 'add_part', id, kind: kind.value, shape: shape.value, size});
    if (!r) return;
    open.add(id);
    objList();
    if (!touched) closeModal();
    toast(
      r.msg +
        (touched
          ? ' — tap Apply for your other changes'
          : kind.value === 'modifier'
            ? ' — set its settings in the parts list'
            : '')
    );
  };
  addc.append(ad, sz, el('small', 'mut', 'Empty size = 60 % of the object (height: 50 %), centred in it.'), addB);
  // profiles act at once; what is typed in the dialog stays for Apply
  const follow = () => f.update(byId(id)?.cfg || {});
  const pr = el('div', 'profs'),
    ps = el('button', 'btn2');
  const chips = () =>
    pr.replaceChildren(
      ...(PROFS?.object || []).map((p) => {
        const b = el('button', 'prof');
        b.append(el('span', '', p.name), el('em', '', `${p.count}`));
        b.title = Object.entries(p.settings)
          .map(([k, v]) => `${k} = ${v}`)
          .join('\n');
        const x = el('span', 'x', '×');
        x.onclick = async (e) => {
          e.stopPropagation();
          if (!confirm(`Delete object profile "${p.name}"?`)) return;
          await postJ('/api/profiles/delete', {kind: 'object', name: p.name});
          await loadProfiles();
          chips();
        };
        b.append(x);
        b.onclick = async () => {
          const r = await op({op: 'apply_profile', kind: 'object', name: p.name, id});
          if (!r) return;
          toast(r.msg);
          follow();
        };
        return b;
      }),
      ps
    );
  ps.innerHTML = `<span class="ic">${icon('save')}</span>Save as profile…`;
  ps.onclick = async () => {
    const n = prompt('Object profile name (e.g. "Tree supports")');
    if (!n) return;
    const r = await postJ('/api/profiles/save', {kind: 'object', name: n, id});
    if (r) {
      toast(r.msg);
      await loadProfiles();
      chips();
    }
  };
  chips();
  box.append(
    el('div', 'sub', 'Object'),
    tf,
    el('div', 'sub', "Profiles — tap to apply (adds to this object's settings)"),
    pr,
    el('div', 'sub', 'Add volume'),
    addc,
    el('div', 'sub', 'Print — empty = global value')
  );
  const f = settingsForm(o.cfg || {}, Object.assign({}, S.settings, S.overrides));
  box.append(f.el);
  const reset = el('button', 'btn2', 'All global'),
    ok = el('button', 'primary', 'Apply');
  let touched = false; // something waits for Apply
  for (const part of [tf, f.el])
    for (const t of ['input', 'change'])
      part.addEventListener(t, (e) => (touched ||= e.target !== RL && e.target.type !== 'search'));
  reset.onclick = async () => {
    if (await op({op: 'set_object', id, cfg: {}})) f.update({}, true);
  };
  ok.onclick = async () => {
    // only what was changed here: somebody else may have edited the object while the dialog was open
    const settings = f.changes();
    if (!settings || !numsOk([...P, ...R, ...K, ...D])) return;
    const e = {},
      any = (v) => v.some((x) => x !== null);
    if (nm.value.trim() && nm.value !== nm.defaultValue) e.name = nm.value;
    if (Object.keys(settings).length) e.settings = settings;
    P.map(typed).forEach((v, i) => v !== null && (e['xyz'[i]] = v));
    if (any(R.map(typed))) e.rot = R.map(typed);
    if (any(K.map(typed))) e.scale = K.map((n, i) => typed(n) && typed(n) * Math.sign(o.group.scale.toArray()[i])); // mirrored stays mirrored
    let said; // e.g. no free space on that plate
    if (+PL.value !== plate) {
      const r = await op({op: 'set_plate', id, plate: +PL.value});
      if (!r) return;
      if (!('x' in e || 'y' in e)) said = r.msg;
      setPlate((plate = +PL.value));
    }
    const r = Object.keys(e).length ? await op({op: 'set_object', id, ...e}) : {};
    if (r) {
      closeModal();
      toast([said, r.msg].filter(Boolean).join('; ') || 'Saved');
    }
  };
  modal(o.name, box, [reset, ok]);
}

function partModal(o, i) {
  const p = o.parts[i],
    box = el('div');
  const nm = el('input');
  nm.defaultValue = p.name;
  nm.style.textAlign = 'left';
  const nr = el('label', 'frm');
  nr.append(el('span', '', 'Name'), nm);
  box.append(
    el('div', 'form'),
    el('div', 'sub', `${PTYPE[p.type]} — settings for this volume (empty = object/global value)`)
  );
  box.firstChild.append(nr);
  // world centre of this volume (move it inside the object)
  const pc = new T.Box3().setFromObject(p.mesh).getCenter(new T.Vector3()).sub(plateOffset(o.plate)),
    pos = ['x', 'y', 'z'].map((a) => numField(`Position ${a.toUpperCase()} (mm)`, pc[a].toFixed(1)));
  box.firstChild.append(...pos.map((n) => n.parentNode));
  // what is typed in the dialog stays when a profile is applied
  const follow = (all) => {
    const cfg = byId(o.id)?.parts[i]?.cfg || {};
    f.update(cfg, all);
    ps.hidden = !Object.keys(cfg).length;
  };
  if (PROFS?.object?.length) {
    const pr = el('div', 'profs');
    for (const q of PROFS.object) {
      const b = el('button', 'prof');
      b.append(el('span', '', q.name), el('em', '', `${q.count}`));
      b.title = Object.entries(q.settings)
        .map(([k, v]) => `${k} = ${v}`)
        .join('\n');
      b.onclick = async () => {
        const r = await op({op: 'apply_profile', kind: 'object', name: q.name, id: o.id, part: i});
        if (!r) return;
        toast(r.msg);
        follow();
      };
      pr.append(b);
    }
    box.append(el('div', 'sub', 'Profiles — tap to apply to this volume'), pr);
  }
  const ps = el('button', 'btn2');
  ps.innerHTML = `<span class="ic">${icon('save')}</span>Save these settings as a profile…`;
  ps.hidden = !Object.keys(p.cfg || {}).length;
  ps.onclick = async () => {
    const n = prompt('Profile name (e.g. "TPU slow")');
    if (!n) return;
    const r = await postJ('/api/profiles/save', {kind: 'object', name: n, id: o.id, part: i});
    if (r) {
      toast(r.msg);
      loadProfiles();
    }
  };
  box.append(ps);
  if (p.type === 'normal_part' && o.parts.filter((q) => q.type === 'normal_part').length > 1) {
    const mv = el('div');
    for (const t of [null, ...objs.filter((x) => x.id !== o.id && x.plate === o.plate)]) {
      const b = el('button', 'btn2', t ? t.name : 'Own object');
      b.onclick = async () => {
        closeModal();
        const r = await op({op: 'extract_part', id: o.id, part: i, ...(t && {into: t.id})});
        if (r?.msg) toast(r.msg);
      };
      mv.append(b, ' ');
    }
    box.firstChild.after(el('div', 'sub', 'Move this part to…'), mv); // the settings stay below their heading
  }
  const f = settingsForm(p.cfg || {}, Object.assign({}, S.settings, S.overrides, o.cfg));
  box.append(f.el);
  const reset = el('button', 'btn2', 'Clear'),
    ok = el('button', 'primary', 'Apply');
  reset.onclick = async () => {
    if (await op({op: 'set_part', id: o.id, part: i, cfg: {}})) follow(true);
  };
  ok.onclick = async () => {
    const settings = f.changes();
    if (!settings || !numsOk(pos)) return;
    const at = Object.fromEntries(pos.map((n, j) => ['xyz'[j], typed(n)]).filter(([, v]) => v !== null)), // omitted axis stays
      e = {};
    if (Object.keys(settings).length) e.settings = settings;
    if (nm.value.trim() && nm.value !== nm.defaultValue) e.name = nm.value;
    if (Object.keys(at).length && !(await op({op: 'move_part', id: o.id, part: i, ...at}))) return;
    if (Object.keys(e).length && !(await op({op: 'set_part', id: o.id, part: i, ...e}))) return;
    closeModal();
    toast('Saved');
  };
  modal(`${o.name} · ${p.name}`, box, [reset, ok], o.id);
}

// row of the Projects and Add object dialogs
function pickRow(ic, t, sub, fn) {
  const b = el('button'),
    x = el('span');
  b.innerHTML = `<span class="ic">${icon(ic)}</span>`;
  two(x, t, sub);
  b.append(x);
  b.onclick = fn;
  return b;
}
$('addBtn').onclick = () => {
  const box = el('div', 'flist');
  const act = (...row) => box.append(pickRow(...row));
  act('up', 'Import STL / 3MF / ZIP', 'from this device — a zip can hold many models', () => {
    closeModal();
    $('add').click();
  });
  for (const [sh, sub] of [
    ['box', '20 × 20 × 20 mm'],
    ['cylinder', 'Ø 20 × 20 mm'],
    ['sphere', 'Ø 20 mm'],
  ])
    act('plus', sh[0].toUpperCase() + sh.slice(1), sub, async () => {
      closeModal();
      const r = await op({op: 'add_primitive', shape: sh, size: [20, 20, 20], plate: curPlate});
      if (r) {
        toast(r.msg);
      }
    });
  modal('Add object', box);
};

// ---------- colour painting (Orca paint_color per triangle)
let PM = null; // {o, tool, size, angle, state, pending: Map(part -> Map(state -> Set(tri))), stroke, dots}
async function refreshPaint(o, gid) {
  const g = await call('/api/paint/' + gid);
  if (o.gid !== gid) return; // something newer is on its way
  if (!g) return (o.gid = null); // the next state tries again
  (g.parts || []).forEach((pb, i) => {
    const p = o.parts[i];
    if (!p) return;
    p.paint = p.saved = pb ? b64(pb.s) : null;
    setLeaves(p, pb);
  });
  recolour();
}
// Orca-style split triangles: the server sends their leaf sub-triangles; drawn as an overlay on top of the base mesh
function setLeaves(p, pp) {
  if (p.overlay) {
    p.mesh.remove(p.overlay);
    p.overlay.geometry.dispose();
    p.overlay = null;
  }
  p.leafSt = null;
  if (!pp || !pp.ls) return;
  const st = b64(pp.ls);
  if (!st.length) return;
  const pos = new Float32Array(b64(pp.lp).buffer),
    g = new T.BufferGeometry();
  g.setAttribute('position', new T.BufferAttribute(pos, 3));
  g.computeVertexNormals();
  g.setAttribute('color', new T.BufferAttribute(new Float32Array(pos.length), 3));
  const m = new T.MeshStandardMaterial({
    roughness: 0.55,
    metalness: 0.02,
    side: T.DoubleSide,
    vertexColors: true,
    polygonOffset: true,
    polygonOffsetFactor: -2,
    polygonOffsetUnits: -2,
  });
  p.overlay = new T.Mesh(g, m);
  p.overlay.raycast = () => {}; // picking stays on the base mesh
  p.leafSt = st;
  p.mesh.add(p.overlay);
}
function colourLeaves(p) {
  if (!p.overlay) return;
  const c = p.overlay.geometry.getAttribute('color'),
    cache = {};
  for (let t = 0; t < p.leafSt.length; t++) {
    const k = p.leafSt[t] || p.extruder,
      v = (cache[k] ??= new T.Color(colour(k)));
    for (let j = 0; j < 3; j++) c.setXYZ(t * 3 + j, v.r, v.g, v.b);
  }
  c.needsUpdate = true;
}
function ensurePaint(p) {
  const n = p.mesh.geometry.getAttribute('position').count / 3;
  if (!p.paint) p.paint = new Uint8Array(n);
  if (!p.mesh.geometry.getAttribute('color')) {
    // start from the part colour, not black
    const arr = new Float32Array(n * 9),
      c = new T.Color(colour(p.extruder));
    for (let i = 0; i < n * 3; i++) arr.set([c.r, c.g, c.b], i * 3);
    p.mesh.geometry.setAttribute('color', new T.BufferAttribute(arr, 3));
  }
  if (!p.local) {
    // centroids + normals in object-local space, built once per part
    const pos = p.mesh.geometry.getAttribute('position'),
      c = new Float32Array(n * 3),
      nr = new Float32Array(n * 3),
      a = new T.Vector3(),
      b = new T.Vector3(),
      d = new T.Vector3();
    for (let t = 0; t < n; t++) {
      a.fromBufferAttribute(pos, t * 3);
      b.fromBufferAttribute(pos, t * 3 + 1);
      d.fromBufferAttribute(pos, t * 3 + 2);
      c.set([(a.x + b.x + d.x) / 3, (a.y + b.y + d.y) / 3, (a.z + b.z + d.z) / 3], t * 3);
      const nn = b.clone().sub(a).cross(d.clone().sub(a)).normalize();
      nr.set([nn.x, nn.y, nn.z], t * 3);
    }
    p.local = {c, nr};
  }
}
function adjacency(p) {
  // triangle neighbours through shared edges (vertices matched by position)
  if (p.adj) return p.adj;
  const pos = p.mesh.geometry.getAttribute('position'),
    n = pos.count / 3,
    key = (i) => `${pos.getX(i).toFixed(4)},${pos.getY(i).toFixed(4)},${pos.getZ(i).toFixed(4)}`;
  const vid = new Map(),
    id = (i) => {
      const k = key(i);
      if (!vid.has(k)) vid.set(k, vid.size);
      return vid.get(k);
    };
  const edges = new Map(),
    adj = Array.from({length: n}, () => []);
  for (let t = 0; t < n; t++) {
    const v = [id(t * 3), id(t * 3 + 1), id(t * 3 + 2)];
    for (const [x, y] of [
      [v[0], v[1]],
      [v[1], v[2]],
      [v[2], v[0]],
    ]) {
      const k = x < y ? `${x}_${y}` : `${y}_${x}`;
      const o = edges.get(k);
      if (o != null) {
        adj[t].push(o);
        adj[o].push(t);
      } else edges.set(k, t);
    }
  }
  return (p.adj = adj);
}
function paintTris(p, pi, tris) {
  const st = PM.state,
    c = p.mesh.geometry.getAttribute('color'),
    col = new T.Color(colour(st || p.extruder));
  let pend = PM.pending.get(pi);
  if (!pend) PM.pending.set(pi, (pend = new Map()));
  let set = pend.get(st);
  if (!set) pend.set(st, (set = new Set()));
  if (p.paint === p.saved) p.paint = p.paint.slice(); // `saved` is needed again when the fill fails
  for (const t of tris) {
    if (p.paint[t] === st) continue;
    p.paint[t] = st;
    set.add(t);
    for (let j = 0; j < 3; j++) c.setXYZ(t * 3 + j, col.r, col.g, col.b);
  }
  if (!p.mesh.material.vertexColors) {
    p.mesh.material.vertexColors = true;
    p.mesh.material.color.set(0xffffff);
    p.mesh.material.needsUpdate = true;
  }
  c.needsUpdate = true;
}
function paintAt(e) {
  cast(e);
  const o = PM.o,
    solid = o.parts.filter((p) => p.type === 'normal_part');
  const h = ray.intersectObjects(solid.map((p) => p.mesh))[0];
  if (!h) return;
  const p = o.parts.find((x) => x.mesh === h.object),
    pi = o.parts.indexOf(p);
  ensurePaint(p);
  o.group.updateMatrixWorld(true);
  const inv = o.group.matrixWorld.clone().invert(),
    hl = h.point.clone().applyMatrix4(inv),
    k = o.group.scale.x;
  if (PM.tool === 'fill') {
    const adj = adjacency(p),
      {nr} = p.local,
      f = h.faceIndex,
      lim = Math.cos((PM.angle * Math.PI) / 180),
      seen = new Set([f]),
      q = [f],
      out = [];
    while (q.length) {
      const t = q.pop();
      out.push(t);
      for (const u of adj[t])
        if (!seen.has(u)) {
          seen.add(u);
          const nprev = nr[t * 3] * nr[u * 3] + nr[t * 3 + 1] * nr[u * 3 + 1] + nr[t * 3 + 2] * nr[u * 3 + 2];
          if (nprev >= lim) q.push(u);
        }
    }
    return paintTris(p, pi, out);
  }
  addDot(h, o);
  // stroke sample (coordinates of the object's plate); spaced at ~1/3 radius
  const last = PM.stroke.at(-1),
    wp = h.point.clone().sub(plateOffset(o.plate));
  if (
    !last ||
    last.pi !== pi ||
    Math.hypot(wp.x - last.center[0], wp.y - last.center[1], wp.z - last.center[2]) > PM.size / 3
  )
    PM.stroke.push({pi, center: [wp.x, wp.y, wp.z], radius: PM.size});
  // instant preview: only triangles the brush covers completely (the server adds the exact edge)
  const pos = p.mesh.geometry.getAttribute('position'),
    r2 = (PM.size / k) ** 2,
    n = pos.count / 3,
    out = [],
    v = new T.Vector3();
  for (let t = 0; t < n; t++) {
    let inside = true;
    for (let j = 0; j < 3 && inside; j++) {
      v.fromBufferAttribute(pos, t * 3 + j);
      inside = v.distanceToSquared(hl) <= r2;
    }
    if (inside) out.push(t);
  }
  previewTris(p, out);
}
const dotGeo = new T.CircleGeometry(1, 28);
function addDot(h, o) {
  // instant feedback: a disc of the brush size lying on the surface
  if (!PM.dots) {
    PM.dots = new T.Group();
    scene.add(PM.dots);
  }
  const n = h.face.normal.clone().transformDirection(o.group.matrixWorld);
  const d = new T.Mesh(
    dotGeo,
    new T.MeshBasicMaterial({
      color: colour(PM.state || o.parts.find((p) => p.mesh === h.object).extruder),
      side: T.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -4,
      polygonOffsetUnits: -4,
    })
  );
  d.scale.setScalar(PM.size);
  d.position.copy(h.point).addScaledVector(n, 0.05);
  d.lookAt(h.point.clone().addScaledVector(n, 1));
  PM.dots.add(d);
}
function clearDots(dots) {
  dots?.removeFromParent();
  dots?.children.forEach((d) => d.material.dispose());
}
function cancelStroke() {
  // second finger = navigation: drop the stroke and its preview
  if (!PM) return;
  PM.stroke = [];
  painting = false;
  clearDots(PM.dots);
  PM.dots = null;
  recolour();
}
function previewTris(p, tris) {
  const c = p.mesh.geometry.getAttribute('color'),
    col = new T.Color(colour(PM.state || p.extruder));
  for (const t of tris) for (let j = 0; j < 3; j++) c.setXYZ(t * 3 + j, col.r, col.g, col.b);
  if (!p.mesh.material.vertexColors) {
    p.mesh.material.vertexColors = true;
    p.mesh.material.color.set(0xffffff);
    p.mesh.material.needsUpdate = true;
  }
  c.needsUpdate = true;
}
// send what was painted since the last time. All of it is queued before the first wait: Slice and closing Paint rely on it
async function flushPaint() {
  if (!PM) return;
  const {o, state, stroke, pending, dots} = PM,
    byPart = {},
    jobs = [];
  Object.assign(PM, {stroke: [], pending: new Map(), dots: null});
  // adaptive brush stroke -> Orca paint trees on the server; the exact result comes back with the state
  for (const {pi, center, radius} of stroke) (byPart[pi] ??= []).push({center, radius});
  for (const [pi, strokes] of Object.entries(byPart))
    jobs.push({op: 'paint_brush', part: +pi, filament: state, strokes});
  for (const [part, m] of pending) {
    const set = Object.fromEntries([...m].filter(([, s]) => s.size).map(([st, s]) => [st, [...s]]));
    if (Object.keys(set).length) jobs.push({op: 'paint', part, set});
  }
  await Promise.all(
    jobs.map(async (j) => {
      const p = o.parts[j.part];
      if (await op({...j, id: o.id})) await o.painted;
      else if (p) p.paint = p.saved; // not painted: the preview goes
    })
  );
  clearDots(dots);
  if (jobs.length) recolour();
}
function pbChips() {
  const C = $('pbChips');
  C.innerHTML = '';
  const er = el('button', 'er' + (PM.state === 0 ? ' on' : ''), '⌫');
  er.title = 'Erase (back to the part filament)';
  er.onclick = () => {
    PM.state = 0;
    pbChips();
  };
  C.append(er);
  for (let i = 1; i <= nPhys() + mix.length; i++) {
    const b = el('button', PM.state === i ? 'on' : '', i);
    b.style.background = chipBg(i);
    b.style.color = i > nPhys() ? '#fff' : ink(fcol(i));
    b.onclick = () => {
      PM.state = i;
      pbChips();
    };
    C.append(b);
  }
}
function pbTri() {
  const n = PM.o.parts
    .filter((p) => p.type === 'normal_part')
    .reduce((s, p) => s + p.mesh.geometry.getAttribute('position').count / 3, 0);
  $('pbTitle').textContent = `Paint · ${PM.o.name} · ${n} △`;
}
function openPaint(o) {
  closePreview();
  selected = o;
  PM = {
    o,
    tool: 'brush',
    size: 4,
    angle: 30,
    state: Math.min(2, nPhys()),
    pending: new Map(),
    stroke: [],
  };
  document.body.classList.add('paint');
  $('paintbar').hidden = false;
  $('sheet').dataset.state = 'peek';
  ctl.mouseButtons = {LEFT: null, MIDDLE: T.MOUSE.DOLLY, RIGHT: T.MOUSE.ROTATE};
  ctl.touches = {ONE: null, TWO: T.TOUCH.DOLLY_ROTATE};
  $('pbHint').textContent = matchMedia('(pointer:fine)').matches
    ? 'Left button paints · right button rotates · wheel zooms'
    : 'One finger paints · two fingers rotate/zoom';
  setTool('brush');
  pbChips();
  pbTri();
  placeBars();
  refresh();
}
function closePaint() {
  if (!PM) return;
  flushPaint();
  PM = null;
  document.body.classList.remove('paint');
  $('paintbar').hidden = true;
  ctl.mouseButtons = {LEFT: T.MOUSE.ROTATE, MIDDLE: T.MOUSE.DOLLY, RIGHT: T.MOUSE.PAN};
  ctl.touches = {ONE: T.TOUCH.ROTATE, TWO: T.TOUCH.DOLLY_PAN};
  if ($('sheet').dataset.state === 'peek') $('sheet').dataset.state = 'half';
  refresh();
}
function setTool(t) {
  PM.tool = t;
  for (const b of $('pbTool').children) b.classList.toggle('on', b.dataset.t === t);
  const s = $('pbSize');
  if (t === 'fill') {
    $('pbLab').textContent = 'Angle';
    Object.assign(s, {min: 5, max: 90, step: 5});
    s.value = PM.angle;
  } else {
    $('pbLab').textContent = 'Size';
    Object.assign(s, {min: 0.5, max: 20, step: 0.5});
    s.value = PM.size;
  }
  $('pbVal').textContent = t === 'fill' ? `${PM.angle}°` : `${PM.size} mm`;
}
$('pbTool').onclick = (e) => e.target.dataset.t && setTool(e.target.dataset.t);
$('pbSize').oninput = () => {
  if (PM.tool === 'fill') PM.angle = +$('pbSize').value;
  else PM.size = +$('pbSize').value;
  setTool(PM.tool);
};
$('pbClose').onclick = closePaint;
$('pbRepl').onclick = async () => {
  // pick a colour used by the object, then the filament that replaces it
  const o = PM.o;
  await flushPaint();
  const used = await call('/api/colours/used?id=' + o.id),
    g = el('div', 'grid');
  if (!used) return;
  for (const i of used) {
    const b = el('button');
    b.style.background = chipBg(i);
    b.style.color = i > nPhys() ? '#fff' : ink(fcol(i));
    if (i > nPhys()) b.style.textShadow = '0 1px 2px #000';
    two(b, i, fname(i));
    b.onclick = () => {
      closeModal();
      pickFilament(0, async (to) => {
        const r = await op({op: 'replace_colour', id: o.id, from: i, to});
        if (r) toast(`Colour ${i} → ${to}`);
      });
    };
    g.append(b);
  }
  modal('Replace which colour?', g);
};
function placeBars() {
  if (!$('paintbar').hidden && !WIDE.matches)
    $('paintbar').style.bottom = innerHeight - $('sheet').getBoundingClientRect().top + 10 + 'px';
}
new ResizeObserver(placeBars).observe($('sheet'));
$('sheet').addEventListener('transitionend', placeBars);

// ---------- G-code preview
const TYPECOL = [
  '#ff8a3d',
  '#ffd166',
  '#4dabf7',
  '#b5543c',
  '#a37bd6',
  '#ef476f',
  '#8ecae6',
  '#4cc9f0',
  '#3a86ff',
  '#ffffff',
  '#52b788',
  '#95d5b2',
  '#8d949b',
  '#adb5bd',
  '#adb5bd',
  '#ff99c8',
  '#666666',
];
const BEAD = (() => {
  const c = [],
    n = [],
    i = [];
  for (const [nx, nz, q] of [
    [
      0,
      1,
      [
        [0, -1, 1],
        [1, -1, 1],
        [0, 1, 1],
        [1, 1, 1],
      ],
    ], // top
    [
      1,
      0,
      [
        [0, 1, 0],
        [1, 1, 0],
        [0, 1, 1],
        [1, 1, 1],
      ],
    ], // left side
    [
      -1,
      0,
      [
        [0, -1, 0],
        [1, -1, 0],
        [0, -1, 1],
        [1, -1, 1],
      ],
    ], // right side
  ]) {
    const k = c.length / 3;
    for (const v of q) (c.push(...v), n.push(nx, nz));
    i.push(k, k + 1, k + 2, k + 2, k + 1, k + 3);
  }
  return {
    c,
    n,
    i,
    vs: `attribute vec3 a; attribute vec3 b; attribute vec3 col; attribute vec2 nrm; attribute float hh;
uniform float w; uniform int topStart; uniform int botStart;
varying vec3 vC; varying vec3 vSide; varying vec3 vUp; varying vec2 vQ;
void main() {
  if (gl_InstanceID < botStart) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; } // below the range: clipped
  vec2 d = b.xy - a.xy; float L = length(d);
  vec2 dir = L > 1e-6 ? d / L : vec2(1.0, 0.0);
  vec3 side = vec3(-dir.y, dir.x, 0.0);
  vec3 p = mix(a, b, position.x) + vec3(dir * (position.x * 2.0 - 1.0) * w * 0.5, 0.0)
    + side * position.y * w * 0.5 + vec3(0.0, 0.0, (position.z - 1.0) * hh);
  // rounded bead: across the top the normal sweeps side to side (vQ.x -1..1), down the sides it sweeps up/down
  // (vQ.y), so each line gets a highlight in its middle and dark edges: neighbouring lines and layers stay apart
  vSide = normalMatrix * side; vUp = normalMatrix * vec3(0.0, 0.0, 1.0);
  vQ = nrm.y > 0.5 ? vec2(position.y, 2.0) : vec2(nrm.x, position.z * 2.0 - 1.0); // y = 2: top face
  vC = gl_InstanceID < topStart ? col * 0.6 : col; // layers below the current one dimmed
  gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
}`,
    fs: `varying vec3 vC; varying vec3 vSide; varying vec3 vUp; varying vec2 vQ;
void main() {
  float s = clamp(vQ.x, -1.0, 1.0), u = clamp(vQ.y, -1.0, 1.0);
  vec2 q = vQ.y > 1.5 ? vec2(s, sqrt(1.0 - s * s)) : vec2(sign(vQ.x) * sqrt(1.0 - u * u), u);
  vec3 n = normalize(normalize(vSide) * q.x + normalize(vUp) * q.y);
  float l = 0.2 + 0.7 * pow(abs(dot(n, normalize(vec3(0.25, 0.45, 1.0)))), 1.5) + 0.12 * abs(dot(n, normalize(vec3(-0.6, -0.2, 0.4))));
  gl_FragColor = vec4(vC * l, 1.0);
  #include <colorspace_fragment>
}`,
  };
})();
async function pvLoad(job) {
  const [meta, buf] = await Promise.all([
    fetch(`/job/${job}/preview.json`).then((r) => r.json()),
    fetch(`/job/${job}/preview.bin`).then((r) => r.arrayBuffer()),
  ]);
  if (meta.error) throw new Error(meta.error);
  const dv = new DataView(buf),
    n = meta.count;
  const R = meta.rec || 12, // 16 B records carry the real nozzle Z + height (gradient sublayers); old jobs: 12 B
    pos = new Float32Array(n * 6),
    hgt = new Float32Array(n),
    tool = new Uint8Array(n),
    typ = new Uint8Array(n),
    ends = new Uint32Array(meta.layers.length);
  for (let i = 0; i < n; i++) {
    const o = i * R,
      L = dv.getUint16(o + 8, true),
      z = R >= 16 ? dv.getUint16(o + 12, true) / 100 : meta.layers[L];
    hgt[i] = R >= 16 ? dv.getUint16(o + 14, true) / 1000 : 0;
    pos.set(
      [
        dv.getInt16(o, true) / 100,
        dv.getInt16(o + 2, true) / 100,
        z,
        dv.getInt16(o + 4, true) / 100,
        dv.getInt16(o + 6, true) / 100,
        z,
      ],
      i * 6
    );
    tool[i] = dv.getUint8(o + 10);
    typ[i] = dv.getUint8(o + 11);
    ends[L] = i + 1;
  }
  for (let L = 1; L < ends.length; L++) ends[L] = Math.max(ends[L], ends[L - 1]);
  // every segment is drawn as a lit bead (top + two sides, line width × layer height) built on the GPU from one
  // instanced 12-vertex template; bare lines made the printed shape hard to read
  const geo = new T.InstancedBufferGeometry(),
    ib = new T.InstancedInterleavedBuffer(pos, 6),
    colA = new T.InstancedBufferAttribute(new Uint8Array(n * 3), 3, true);
  geo.setAttribute('position', new T.Float32BufferAttribute(BEAD.c, 3)); // (along 0..1, side ±1, up 0..1)
  geo.setAttribute('nrm', new T.Float32BufferAttribute(BEAD.n, 2)); // normal as (side, up)
  geo.setIndex(BEAD.i);
  geo.setAttribute('a', new T.InterleavedBufferAttribute(ib, 3, 0));
  geo.setAttribute('b', new T.InterleavedBufferAttribute(ib, 3, 3));
  geo.setAttribute('col', colA);
  geo.instanceCount = n;
  const zs = meta.layers,
    dz = zs
      .slice(1)
      .map((z, i) => z - zs[i])
      .sort((p, q) => p - q),
    h0 = dz.length ? dz[dz.length >> 1] || 0.2 : 0.2,
    mat = new T.ShaderMaterial({
      uniforms: {
        w: {value: 0.42}, // ponytail: fixed bead width; per-segment widths if it ever matters
        topStart: {value: 0},
        botStart: {value: 0},
      },
      vertexShader: BEAD.vs,
      fragmentShader: BEAD.fs,
      side: T.DoubleSide,
    }),
    mesh = new T.Mesh(geo, mat);
  for (let i = 0; i < n; i++) if (!(hgt[i] > 0)) hgt[i] = h0; // real height per bead, else the median layer step
  geo.setAttribute('hh', new T.InstancedBufferAttribute(hgt, 1));
  mesh.frustumCulled = false;
  const grp = new T.Group();
  grp.add(mesh);
  return {meta, tool, typ, ends, colA, geo, mat, grp};
}
// the plates that have layers
const pvJobs = (r) => {
  const l = (r.plates || []).filter((x) => x.ok);
  return l.length ? l : [{job: r.job, plate: 1}];
};
const pvKey = (r) =>
  pvJobs(r)
    .map((x) => `${x.plate}:${x.job}`)
    .join();
let pvWant = null; // key of the layers that are shown or being loaded
const LOADING = 'Loading preview…';
// r = slice result: every sliced plate is shown at its own place on the bed
async function openPreview(r) {
  closePaint();
  const jobs = pvJobs(r),
    key = pvKey(r);
  if (pvWant === key) return;
  pvWant = key;
  toast(LOADING);
  let parts;
  try {
    parts = await busy(Promise.all(jobs.map((j) => pvLoad(j.job))));
  } catch (e) {
    if (pvWant !== key) return;
    closePreview();
    return toast(e.message, true);
  }
  if (pvWant !== key) return; // closed, or another slice is wanted by now
  const sheet = PV ? $('sheet').dataset.state : 'peek'; // layers that are only replaced leave the sheet alone
  closePreview();
  pvWant = key;
  parts.forEach((p, i) => {
    p.plate = jobs[i].plate;
    p.grp.position.copy(plateOffset(p.plate));
    scene.add(p.grp);
  });
  PV = {parts};
  const pl = parts.some((p) => p.plate === curPlate) ? curPlate : parts[0].plate;
  if (pl !== curPlate) {
    curPlate = pl;
    view(lastView);
    objList();
  }
  for (const o of objs) o.group.visible = false;
  wipeMeshes.forEach((w) => (w.visible = false));
  const nl = Math.max(...parts.map((p) => p.ends.length));
  $('pvLo').max = $('pvSlider').max = nl - 1;
  $('pvLo').value = 0;
  $('pvSlider').value = nl - 1;
  $('prevbar').hidden = false;
  $('sheet').dataset.state = sheet;
  placePrevbar();
  setMode('prev');
  selected = null;
  refresh();
  pvColour('tool');
  pvLayer();
  if ($('toast').textContent === LOADING) $('toast').hidden = true;
}
function pvColour(mode) {
  const col = new T.Color(),
    cache = {};
  for (const P of PV.parts) {
    const c = P.colA.array,
      n = P.tool.length;
    for (let i = 0; i < n; i++) {
      const k = mode === 'tool' ? P.tool[i] : 100 + P.typ[i];
      const v = (cache[k] ??= col.set(mode === 'tool' ? fcol(P.tool[i] + 1) : TYPECOL[P.typ[i]] || '#888').clone());
      c[i * 3] = v.r * 255;
      c[i * 3 + 1] = v.g * 255;
      c[i * 3 + 2] = v.b * 255;
    }
    P.colA.needsUpdate = true;
  }
  PV.dirty = true;
  for (const b of $('pvMode').children) b.classList.toggle('on', b.dataset.m === mode);
  const leg = $('pvLegend');
  leg.innerHTML = '';
  if (mode === 'tool') S.filaments.forEach((f, i) => leg.append(swatch(f.colour, i + 1)));
  else
    [...new Set(PV.parts.flatMap((P) => [...new Set(P.typ)].map((t) => [t, P.meta.types[t]])).map((x) => x.join('|')))]
      .map((x) => x.split('|'))
      .sort((p, q) => p[0] - q[0])
      .forEach(([t, name]) => leg.append(swatch(TYPECOL[t], name)));
}
// range mode: layers lo..hi (below hi dimmed); single mode: only hi
function pvLayer(e) {
  const lo = $('pvLo'),
    hi = $('pvSlider'),
    one = $('pvDual').classList.contains('one');
  // the thumbs don't cross; the bottom one plays no part in single mode
  if (!one && +lo.value > +hi.value) e?.target === hi ? (hi.value = lo.value) : (lo.value = hi.value);
  const H0 = +hi.value,
    B0 = one ? H0 : +lo.value,
    m = +hi.max || 1,
    st = (L, P) => (L ? P.ends[L - 1] : 0);
  for (const P of PV.parts) {
    const H = Math.min(H0, P.ends.length - 1), // plates can differ in height
      B = Math.min(B0, H);
    P.geo.instanceCount = P.ends[H];
    P.mat.uniforms.topStart.value = st(H, P);
    P.mat.uniforms.botStart.value = st(B, P);
  }
  PV.dirty = true;
  $('pvDual').style.setProperty('--a', B0 / m);
  $('pvDual').style.setProperty('--b', H0 / m);
  lo.style.zIndex = B0 > m / 2 ? 2 : ''; // both thumbs at the top: the bottom one must stay grabbable
  const P = PV.parts.find((p) => p.plate === curPlate);
  if (!P) return ($('pvLayer').textContent = `Plate ${curPlate} has no layers`);
  const H = Math.min(H0, P.ends.length - 1),
    B = Math.min(B0, H),
    z = P.meta.layers;
  $('pvLayer').textContent =
    B === H
      ? `Layer ${H + 1} / ${P.ends.length} · Z ${z[H].toFixed(2)} mm`
      : `Layers ${B + 1}–${H + 1} / ${P.ends.length} · Z ${z[B].toFixed(2)}–${z[H].toFixed(2)}`;
}
function setMode(m) {
  document.body.classList.toggle('prev', m === 'prev');
  for (const b of $('modeSeg').children) b.classList.toggle('on', b.dataset.mode === m);
}
function closePreview() {
  pvWant = null;
  setMode('prep');
  if (!PV) return;
  for (const P of PV.parts) {
    scene.remove(P.grp);
    P.geo.dispose();
    P.mat.dispose();
  }
  PV = null;
  for (const o of objs) o.group.visible = true;
  wipeMeshes.forEach(
    (w, i) => (w.visible = (S.wipe.need?.[i] ?? S.wipe.enabled) && objs.some((o) => o.plate === i + 1))
  );
  $('prevbar').hidden = true;
  if ($('sheet').dataset.state === 'peek') $('sheet').dataset.state = 'half';
}
function placePrevbar() {
  if (!$('prevbar').hidden && !WIDE.matches)
    $('prevbar').style.bottom = innerHeight - $('sheet').getBoundingClientRect().top + 10 + 'px';
}
new ResizeObserver(placePrevbar).observe($('sheet'));
$('sheet').addEventListener('transitionend', placePrevbar);
$('pvSlider').oninput = $('pvLo').oninput = pvLayer;
$('pvRangeMode').onclick = (e) => {
  const r = e.target.dataset.r;
  if (!r) return;
  $('pvDual').classList.toggle('one', r === 'one');
  for (const b of $('pvRangeMode').children) b.classList.toggle('on', b.dataset.r === r);
  pvLayer();
};
$('pvMode').onclick = (e) => e.target.dataset.m && pvColour(e.target.dataset.m);
$('pvClose').onclick = closePreview;

// ---------- object tools (all via server ops)
$('rail').onclick = async (e) => {
  const a = e.target.closest('[data-a]')?.dataset.a;
  if (!a) return;
  if (a === 'arr') {
    const r = await op({op: 'arrange', plate: curPlate});
    if (r) toast(r.off_bed?.length ? `Did not fit: ${r.off_bed.join(', ')}` : 'Arranged', !!r.off_bed?.length);
    return;
  }
  const o = selected;
  if (!o) return toast('Select an object first — tap it in the 3D view or in the list', true);
  if (a === 'set') return objectModal(o);
  if (a === 'paint') return PM ? closePaint() : openPaint(o);
  if (a === 'gz') {
    $('gzMenu').hidden = !$('gzMenu').hidden;
    return;
  } // tool picker opens to the right
  if (a.startsWith('gz-')) {
    GZ = a.slice(3);
    LAY = null;
    $('gzMenu').hidden = true;
    return gizmo();
  }
  if (a === 'lay') {
    LAY = LAY ? null : o.id;
    gizmo();
    return LAY && toast('Tap the face that should lie on the bed');
  }
  if (a === 'drop') {
    const r = await op({op: 'drop', id: o.id});
    return r?.msg && toast(r.msg);
  }
  if (a === 'split') {
    const box = el('div');
    box.append(el('p', null, 'Disconnected pieces of this model become…'));
    for (const [to, label] of [
      ['objects', 'Separate objects'],
      ['parts', 'Parts of this object'],
    ]) {
      const b = el('button', 'btn2', label);
      b.onclick = async () => {
        closeModal();
        const r = await op({op: 'split', id: o.id, to});
        if (r?.msg) toast(r.msg);
      };
      box.append(b, ' ');
    }
    const others = objs.filter((x) => x.id !== o.id && x.plate === o.plate);
    if (others.length) {
      box.append(el('p', null, 'Or group: put this object into…'));
      for (const t of others) {
        const b = el('button', 'btn2', t.name);
        b.onclick = async () => {
          closeModal();
          const r = await op({op: 'merge_object', id: t.id, src: o.id});
          if (r?.msg) toast(r.msg);
        };
        box.append(b, ' ');
      }
    }
    return modal('Split / group ' + o.name, box);
  }
  const r = await op(a === 'del' ? {op: 'del', id: o.id} : {op: 'dup', id: o.id, arrange: false});
  if (r?.msg) toast(r.msg);
};

// ---------- picking / dragging (local while dragging, one op on release)
const ray = new T.Raycaster(),
  ptr = new T.Vector2(),
  plane = new T.Plane(); // the grabbed point moves in it
// drag: {id (pointer), p0 (grabbed point), d (way so far)} + {o (object id), m0} or {wipe, i, at, x, y}
let drag = null,
  down = null; // {id, x, y}: where the finger or button went down
function cast(e) {
  ptr.set((e.clientX / innerWidth) * 2 - 1, (-e.clientY / innerHeight) * 2 + 1);
  ray.setFromCamera(ptr, cam);
}
function grab(e, h, what) {
  // flat over the bed at the height of the finger. From the side only left and right: there a pixel up would be metres
  const flat = Math.abs(ray.ray.direction.z) > 0.25;
  plane.setFromNormalAndCoplanarPoint(
    flat ? new T.Vector3(0, 0, 1) : cam.getWorldDirection(new T.Vector3()).setZ(0).normalize(),
    h.point
  );
  drag = {id: e.pointerId, p0: h.point.clone(), d: new T.Vector3(), ...what};
  ctl.enabled = false;
}
function dragDraw() {
  const {d, at, m0} = drag;
  if (drag.wipe) return showWipe(Object.assign(drag, {x: at[0] + d.x, y: at[1] + d.y}));
  const g = byId(drag.o)?.group;
  if (g) place(g, new T.Matrix4().makeTranslation(d).multiply(m0));
}
// give the drag up, everything back to the server's state: a second finger came or the phone took the touch away
function cancelDrag() {
  if (!drag && !tc.dragging) return;
  drag = pv0 = null; // without pv0 the gizmo's mouseUp sends nothing
  tc.pointerUp(null);
  ctl.enabled = true;
  apply();
}
// a finished drag. The object stays where it was put (o.wait) until the server has answered
async function sendMove(o, more) {
  const p = plateAt(bbox(o).getCenter(new T.Vector3()));
  if (p && p !== o.plate) {
    // dropped onto another plate: from now on in that plate's coordinates
    place(o.group, new T.Matrix4().makeTranslation(plateOffset(o.plate).sub(plateOffset(p))).multiply(o.group.matrix));
    plateGroups[p - 1].add(o.group);
    o.plate = curPlate = p;
  }
  o.wait = (o.wait || 0) + 1;
  const r = await op({op: 'move', id: o.id, m: getM(o.group), plate: o.plate, ...more});
  o.wait--;
  if (r?.msg) toast(r.msg);
  apply();
}
const meshes = () => objs.flatMap((o) => o.group.children);
let painting = false,
  armAt = 0;
const fingers = new Set();
const pick = (e) => {
  cast(e);
  return ray.intersectObjects(meshes())[0];
};
// a second finger is navigation: what the first one began goes back. On the window, before OrbitControls sees the finger
addEventListener(
  'pointerdown',
  (e) => {
    if (e.target !== cv || !S || PV) return;
    if (e.isPrimary) fingers.clear();
    fingers.add(e.pointerId);
    if (fingers.size < 2) {
      // from the side the middle handle is hidden and the arrows meet there: the middle is an ordinary drag of the object then
      const c = pivot.position.clone().project(cam),
        off = Math.hypot(((c.x + 1) / 2) * innerWidth - e.clientX, ((1 - c.y) / 2) * innerHeight - e.clientY);
      if (GZ === 'move' && !selPart && Math.abs(tc.eye.z) < 0.2 && off < innerHeight / 30) tc.enabled = false;
      return;
    }
    tc.enabled = false;
    down = null;
    cancelStroke();
    cancelDrag();
  },
  true
);
function lifted(e) {
  fingers.delete(e.pointerId);
  if (!fingers.size) tc.enabled = true;
}
cv.addEventListener('pointerdown', (e) => {
  if (fingers.size > 1) return;
  down = {id: e.pointerId, x: e.clientX, y: e.clientY};
  if (!S || PV) return;
  if (PM) {
    if (e.button === 0 && e.isPrimary) {
      painting = true;
      if (e.pointerType === 'touch')
        armAt = performance.now() + 90; // wait whether a second finger follows
      else {
        armAt = 0;
        paintAt(e);
      }
    }
    return;
  }
  // TransformControls (registered first) grabbed a handle / the tap picks a face / the other buttons move the view
  if (tc.dragging || LAY || e.button !== 0) return;
  cast(e);
  const h = ray.intersectObjects([...wipeMeshes.filter((w) => w.visible), ...meshes()], false)[0], // whatever is in front
    i = wipeMeshes.indexOf(h?.object);
  if (i >= 0) {
    const at = wipeMeshes[i].userData.at;
    grab(e, h, {wipe: true, i, at, x: at[0], y: at[1]});
  } else if (h && h.object.userData.obj === selected) grab(e, h, {o: selected.id, m0: selected.group.matrix.clone()});
});
cv.addEventListener('pointermove', (e) => {
  if (!ctl.enabled) ctl._trackPointer(e); // a pinch that follows starts from where the finger is now
  if (painting && PM && PM.tool === 'brush') {
    if (fingers.size === 1 && performance.now() >= armAt) paintAt(e);
    return;
  }
  if (drag?.id !== e.pointerId) return;
  cast(e);
  const p = ray.ray.intersectPlane(plane, new T.Vector3());
  if (!p) return;
  drag.d = p.sub(drag.p0).setZ(0);
  dragDraw();
});
addEventListener('pointercancel', (e) => {
  lifted(e);
  cancelStroke();
  painting = false;
  if (down?.id !== e.pointerId) return;
  down = null;
  cancelDrag();
});
// on the window, before TransformControls ends its drag
addEventListener(
  'pointerup',
  async (e) => {
    lifted(e);
    if (painting) {
      painting = false;
      if (PM && e.pointerType === 'touch' && !PM.stroke.length) paintAt(e); // a tap: one fill, or one dot of the brush
      flushPaint();
      return;
    }
    if (PM || down?.id !== e.pointerId) return;
    const finger = e.pointerType === 'touch',
      way = Math.hypot(e.clientX - down.x, e.clientY - down.y),
      moved = way > (finger ? 12 : tc.dragging ? 3 : 6);
    down = null;
    if (tc.dragging) {
      // its handles reach over the neighbours: a tap on one of them means that object
      const o = !moved && pick(e)?.object.userData.obj,
        tap = way <= (finger ? 4 : 3); // a shaky tap on a handle is no move; a bit more is a small correction
      if (tap || (o && o !== selected)) cancelDrag();
      if (!o || o === selected) return;
    }
    if (drag) {
      const d = drag;
      if (!moved) return cancelDrag();
      drag = null; // before the request: the next drag may begin while it runs
      ctl.enabled = true;
      if (!d.wipe) return byId(d.o) && sendMove(byId(d.o));
      const r = await op({op: 'set_wipe', x: d.x, y: d.y, plate: d.i + 1});
      if (r?.msg) toast(r.msg);
      return apply();
    }
    if (e.target !== cv || !S || moved || PV) return;
    const h = pick(e);
    if (LAY && h?.object.userData.obj === selected) return layOnFace(selected, h);
    selected = h ? h.object.userData.obj : null;
    const pi = selected ? selected.parts.findIndex((p) => p.mesh === h.object && p.type !== 'normal_part') : -1;
    selPart = pi >= 0 ? {id: selected.id, i: pi} : null; // tapping a see-through volume picks it for the gizmo
    if (selected) curPlate = selected.plate;
    refresh();
  },
  true
);
async function layOnFace(o, h) {
  // rotate about the bbox centre so the tapped face's normal points down, then drop onto the bed
  const n = h.face.normal.clone().applyMatrix3(new T.Matrix3().getNormalMatrix(h.object.matrixWorld)).normalize(),
    q = new T.Quaternion().setFromUnitVectors(n, new T.Vector3(0, 0, -1));
  const c = bbox(o).getCenter(new T.Vector3()).sub(plateOffset(o.plate));
  place(o.group, about(c, turn(q)).multiply(o.group.matrix));
  LAY = null;
  return sendMove(o, {drop: true});
}

// ---------- server
// top progress bar while any slow request is in flight (uploads, ops, geometry fetch)
let nBusy = 0;
const busy = (p) => {
  $('busy').hidden = false;
  nBusy++;
  return Promise.resolve(p).finally(() => {
    if (!--nBusy) $('busy').hidden = true;
  });
};
// every request: the JSON reply, or {error, lost} when the server can't be reached or something else answers. Never throws
async function req(url, opt) {
  try {
    const res = await fetch(url, opt),
      r = await res.json().catch(() => null);
    return r && (res.ok || r.error)
      ? r
      : {lost: true, error: `Unreadable answer from the server (${res.status}), try again`};
  } catch {
    return {lost: true, error: 'Server not reachable. Check the connection and try again'};
  }
}
// ... with the progress bar; a failure is shown and gives null. ok together with an error = done, with something to tell
async function call(url, opt) {
  const r = await busy(req(url, opt));
  if (!r.error || r.ok) return r;
  toast(r.error, true);
  return null;
}
const postJ = (url, o) => call(url, {method: 'POST', body: JSON.stringify(o || {})});
let lastEdit = Promise.resolve(); // edits go out one after another: of two quick taps the second must not arrive first
const edited = () => Promise.race([lastEdit, new Promise((r) => setTimeout(r, 10000))]); // one stuck on a dead connection must not hold up the rest
const edit = (url, o) => (lastEdit = edited().then(() => postJ(url, o)));
// volumes, plates and mixes are removed by their number: until the list is redrawn a second tap on a bin would hit the next one.
// Only for 15 s (the 10 above and the request itself): an answer that never comes must not block the bins for good
let removing = 0; // when the removal on its way was asked for
// resolves when the change is on the screen, so callers can read S and objs right away
async function op(body) {
  const bin = ['del_part', 'del_plate', 'mix_del'].includes(body.op);
  if (bin && Date.now() - removing < 15000) return null;
  if (bin) removing = Date.now();
  try {
    const r = await edit('/api/op', body);
    if (r?.rev) await seen(r.rev);
    return r;
  } finally {
    if (bin) removing = 0;
  }
}
async function seen(rev) {
  // the push normally comes before the reply; if it doesn't come at all (dead event stream), fetch the state
  for (const t = Date.now(); shown < rev && Date.now() - t < 3000;) await new Promise((r) => setTimeout(r, 25));
  if (shown >= rev) return;
  if (latest.rev < rev) connect(); // no push at all: the event stream is dead
  const st = await req('/api/state');
  if (!st.error && st.rev >= latest.rev) await apply(st);
}

$('fileBtn').onclick = async () => {
  const fs = await call('/api/files'),
    box = el('div', 'flist');
  if (!fs) return;
  const act = (...row) => box.append(pickRow(...row));
  const go = (p) => {
    closeModal();
    toast('Loading…');
    p.then((r) => {
      if (r) {
        $('toast').hidden = true;
        selected = null;
        if (r.warnings?.length) modal('Not everything was kept', notes([], r.warnings));
      }
    });
  };
  act('new', 'New project', 'Empty U1 plate, 4 filaments', () => go(postJ('/api/new')));
  const up = Object.assign(el('input'), {type: 'file', accept: '.3mf', hidden: true});
  up.onchange = () => {
    const f = up.files[0];
    if (f) go(call('/api/upload?name=' + encodeURIComponent(f.name), {method: 'POST', body: f}));
  };
  act('up', 'Upload from device', '3MF project', () => up.click());
  box.append(up);
  const groups = {};
  for (const f of fs.filter((f) => /\.3mf$/i.test(f))) (groups[f.split('/')[0]] ??= []).push(f);
  for (const [g, list] of Object.entries(groups)) {
    box.append(el('h4', '', g));
    for (const f of list)
      act(
        'file',
        f
          .split('/')
          .pop()
          .replace(/\.3mf$/i, ''),
        g,
        () => go(postJ('/api/open', {path: f}))
      );
  }
  modal('Projects', box);
};

$('add').onchange = async (e) => {
  const f = e.target.files[0];
  e.target.value = '';
  if (!f) return;
  toast(/\.zip$/i.test(f.name) ? 'Unpacking…' : 'Adding…');
  const r = await busy(req(`/api/add?name=${encodeURIComponent(f.name)}&plate=${curPlate}`, {method: 'POST', body: f}));
  if (r.ok)
    toast(
      r.added > 1
        ? `Added ${r.added} objects from ${f.name}`
        : r.msg
          ? `Added ${f.name} — ${r.msg}`
          : `Added: ${f.name}`
    );
  else if (!r.ignored?.length) return toast(r.error, true);
  if (r.ignored?.length) {
    // a zip with other stuff in it: say what was skipped
    const intro = r.ok
      ? `Added ${count(r.added, 'object')}${r.folder ? ` (files saved in ${r.folder})` : ''}. These were skipped:`
      : r.error + '. Skipped:';
    modal(`Skipped ${count(r.ignored.length, 'file')}`, notes([intro, ...(r.warnings || [])], r.ignored));
  } else if (r.warnings?.length) modal('Not everything was kept', notes([], r.warnings));
};
// lines of text and a list below: skipped files {file, why} or plain messages
function notes(lines, items) {
  const box = el('div', 'ignored'),
    ul = el('ul');
  box.append(...lines.map((t) => el('p', '', t)), ul);
  for (const x of items) {
    const li = el('li', '', x.file ? null : x);
    if (x.file) li.append(el('b', '', x.file), el('small', 'mut', ' — ' + x.why));
    ul.append(li);
  }
  return box;
}

// file name on the printer: defaults like Orca's "<project>_<types>_<time>", editable; asks before overwriting
function defaultName(d) {
  const types = [...new Set(S.filaments.map((f) => f.type))].join('-'),
    t = (d.time || '').replace(/\s*\d+s$/, '').replace(/\s+/g, '');
  return [projName || 'u1web', S.plates > 1 ? 'plate' + d.plate : '', types, t].filter(Boolean).join('_');
}
async function askName(d) {
  const n = prompt('File name on the printer', defaultName(d));
  return n && n.trim().replace(/\.gcode$/i, '');
}
async function sendGcode(body) {
  const post = (b) => busy(req('/api/printer/send', {method: 'POST', body: JSON.stringify(b)}));
  let r = await post(body);
  if (r.stale) {
    if (
      !confirm(
        'This G-code is from before your latest changes. Send the OLD version anyway?\n(Cancel and press Slice to include the changes.)'
      )
    )
      return null;
    body = {...body, stale_ok: true};
    r = await post(body);
  }
  if (r.exists) {
    if (!confirm(`"${r.file}" already exists on the printer. Overwrite it?`)) return null;
    r = await post({...body, overwrite: true});
  }
  if (r.error) {
    toast(r.error, true);
    return null;
  }
  return r;
}
function plateResult(R, d, multi) {
  // one plate: thumb, time and grams; then Send / Print / G-code in one row
  if (!d.ok) {
    R.append(el('div', 'warn', `⚠ Plate ${d.plate}: ${d.error}`));
    return;
  }
  const top = el('div', 'rt' + (multi ? ' pl' : '')),
    tg = el('div', 'tg');
  if (multi) top.append(el('b', 'pn', d.plate));
  if (d.thumb) {
    const im = el('img', 'thumb');
    im.src = d.thumb;
    im.title = 'Thumbnail embedded in the G-code (shown on the printer)';
    top.append(im);
  }
  tg.append(
    el('span', 'big', d.time || '?'),
    el(
      'small',
      'mut',
      `${d.grams || '?'} g of filament` +
        (d.tower_g ? ` · ${d.tower_g} g prime tower, ${(d.grams - d.tower_g).toFixed(1)} g print` : '')
    )
  );
  top.append(tg);
  R.append(top);
  const a = el('a');
  a.href = d.gcode;
  a.download = ''; // the server names the file; without this an error would replace the whole page
  a.innerHTML = `<span class="ic">${icon('dl')}</span>G-code`;
  const pr = el('div', 'rt'),
    send = el('button', 'btn2'),
    go = el('button', 'btn2 go');
  send.innerHTML = `<span class="ic">${icon('send')}</span>Send`;
  go.innerHTML = `<span class="ic">${icon('printer')}</span>Print`;
  send.title = 'Upload the G-code to the U1 (start it on the printer)';
  go.title = 'Upload and start printing now';
  a.title = 'Download the G-code';
  send.onclick = async () => {
    const name = await askName(d);
    if (!name) return;
    send.disabled = true;
    const r = await sendGcode({name, plate: d.plate});
    send.disabled = false;
    if (r) toast(`Uploaded ${r.file} — start it on the printer`);
  };
  go.onclick = async () => {
    await loadPrinter();
    if (PR?.state === 'printing' || PR?.state === 'paused')
      return toast(`Printer is ${PR.state} (${PR.file}) — use Send instead`, true);
    const name = await askName(d);
    if (!name) return;
    if (
      !confirm(
        `Start printing "${name}" on the U1 now?\n${multi ? `Plate ${d.plate}: ` : ''}${d.time}, ${d.grams} g. Check the bed is clear.`
      )
    )
      return;
    go.disabled = true;
    const r = await sendGcode({start: true, name, plate: d.plate});
    go.disabled = false;
    if (r) toast(r.started ? `Printing ${r.file}` : `Uploaded ${r.file} (queued: ${r.queued})`);
  };
  pr.append(send, go, a);
  R.append(pr);
}
// Slice joins an object hanging in the air with the one it touches: right for a hat, wrong for one lifted by accident
const mergedNote = (d) =>
  ['Joined before slicing:', ...d.merged, 'If you did not want that: Undo, then Drop onto the bed.'].join('\n');
function showResult(d) {
  const R = $('result');
  R.hidden = false;
  R.className = d.ok ? (d.stale ? 'stale' : '') : 'err';
  R.innerHTML = '';
  $('slice').classList.toggle('attn', !!d.stale || !d.ok);
  $('slice').classList.toggle('quiet', !!d.ok && !d.stale);
  const pls = d.plates || [{...d, plate: 1}],
    nums = (l) => `plate ${l.join(', ')}`,
    bad = pls.filter((p) => !p.ok).map((p) => p.plate),
    printed = new Set(objs.filter((o) => !o.role).map((o) => o.plate)),
    // Claude can slice a single plate
    left = d.stale ? [] : [...printed].filter((n) => !pls.some((p) => p.plate === n)).sort((p, q) => p - q);
  if (left.length || bad.length) $('slice').classList.replace('quiet', 'attn');
  const bar = el('div', 'rbar'),
    tg = el('button', 'ibtn'),
    x = el('button', 'ibtn');
  bar.append(
    el(
      'span',
      '',
      !d.ok ? 'Slicing failed' : `${d.stale ? 'Old slice' : 'Sliced'} · ${d.time || '?'} · ${d.grams || '?'} g`
    ),
    tg,
    x
  );
  // what the collapsed panel would hide
  const hint = [
    bad.length && nums(bad) + ' failed',
    left.length && nums(left) + ' not sliced',
    d.warning && 'warning',
    d.merged?.length && 'objects joined',
  ].filter(Boolean);
  if (d.ok && hint.length) bar.firstChild.append(el('b', '', ' · ⚠ ' + hint.join(', ')));
  tg.innerHTML = icon('chev');
  tg.title = 'Collapse / expand';
  tg.onclick = () => {
    localStorage.resMin = localStorage.resMin === '1' ? '' : '1';
    R.classList.toggle('min', localStorage.resMin === '1');
  };
  x.innerHTML = icon('x');
  x.title = 'Discard this slice';
  x.onclick = () => op({op: 'clear_result'});
  R.classList.toggle('min', localStorage.resMin === '1');
  R.append(bar);
  if (!d.ok) {
    R.append(el('div', '', d.error));
    return;
  }
  if (d.stale) {
    const w = el('div', 'stalebar');
    w.append(el('span', '', '⟳ The plate changed since this slice — slice again'));
    const b = el('button', 'btn2', slicing() ? 'Abort slicing' : 'Slice again');
    b.id = 'sliceAgain';
    b.onclick = () => $('slice').click(); // while slicing the main button aborts
    w.append(b);
    R.append(w);
  }
  if (d.merged?.length) R.append(el('div', 'warn', '⚠ ' + mergedNote(d)));
  const multi = S.plates > 1;
  if (left.length)
    R.append(el('div', 'warn', `⚠ Not sliced yet: ${nums(left)}. Tap Slice, the other plates keep their G-code`));
  if (pls.length - bad.length > 1)
    R.append(
      el(
        'div',
        'rsum',
        `${pls.length - bad.length} plates · ${d.time} · ${d.grams} g total — each plate is its own G-code, print them one after another`
      )
    );
  for (const p of pls) plateResult(R, p, multi);
  if (d.warning) {
    const w = el('div', 'warn');
    w.append(el('span', '', '⚠ ' + d.warning));
    if (/support/i.test(d.warning) && S.settings.enable_support !== '1' && S.overrides.enable_support !== '1') {
      const b = el('button', 'btn2', 'Enable supports');
      b.onclick = async () => {
        if (await op({op: 'set_global', settings: {enable_support: '1'}})) toast('Supports enabled — slice again');
      };
      w.append(b);
    }
    R.append(w);
  }
  const each = (d.grams_each || '')
    .split(',')
    .map(Number)
    .filter((x) => !isNaN(x));
  if (each.reduce((p, q) => p + q, 0) > 0) {
    const bars = el('div', 'bars'),
      leg = el('div', 'legend');
    each.forEach((g, i) => {
      if (!g) return;
      const b = el('i');
      b.style.flex = g;
      b.style.background = fcol(i + 1);
      bars.append(b);
      leg.append(swatch(fcol(i + 1), `${i + 1}: ${g.toFixed(1)} g`));
    });
    R.append(bars, leg);
  }
}
$('modeSeg').onclick = (e) => {
  const m = e.target.dataset.mode;
  if (!m || e.target.disabled) return;
  m === 'prev' ? openPreview(S.result) : closePreview();
};
let sliceTimer = 0,
  asked = false; // our own request to slice is on its way: shown at once, before the server says so
const slicing = () => asked || !!latest?.slicing;
function showSlicing() {
  const b = $('slice'),
    on = slicing();
  b.classList.toggle('busy', on);
  if ($('sliceAgain')) $('sliceAgain').textContent = on ? 'Abort slicing' : 'Slice again';
  clearInterval(sliceTimer);
  if (!on) {
    b.lastChild.textContent = 'Slice';
    return;
  }
  b.lastChild.textContent = 'Slicing… tap to abort';
  const tick = async () => {
    const p = await req('/api/slice_progress');
    if (!p.stage || !slicing()) return;
    b.lastChild.textContent = `${p.of > 1 ? `Plate ${p.plate}/${p.of} · ` : ''}${p.stage} · ${Math.round(p.elapsed)}s · tap to abort`;
  };
  tick();
  sliceTimer = setInterval(tick, 800);
}
$('slice').onclick = async () => {
  if (slicing()) {
    // second tap = abort, also when our request still waits for the edits below
    asked = false;
    showSlicing();
    return postJ('/api/slice_abort');
  }
  closePreview();
  closePaint();
  asked = true;
  showSlicing();
  await edited(); // a value typed or a stroke painted just before the tap belongs to this slice
  if (!slicing()) return; // aborted meanwhile
  const had = latest.result?.job,
    d = await busy(req('/api/slice', {method: 'POST', body: '{}'}));
  asked = false;
  showSlicing();
  if (!d.ok) {
    if (d.lost && (slicing() || latest.result?.job !== had)) return; // only the reply got lost, the pushed state has it
    toast(d.error, !d.aborted);
    if ($('sheet').dataset.state === 'peek') $('sheet').dataset.state = 'half';
    return;
  }
  if (PM)
    toast('Sliced: tap Layers to see it'); // painting again meanwhile: not under the brush
  else await openPreview(d);
  if (d.reused) toast('Nothing changed since the last slice — showing it');
  else if (d.error)
    toast(d.error, true); // some plates failed, the others are fine
  else if (d.merged?.length) toast(mergedNote(d), true);
};
$('save').onclick = async () => {
  let name = projName || 'project';
  while ((name = prompt('Project name (saved to the projects folder)', name))) {
    let d = await edit('/api/save', {name}); // after the edits still on their way
    if (d?.exists) {
      if (!confirm(`There is already a project "${d.name}". Replace it with this one?`)) continue; // ask for another name
      d = await edit('/api/save', {name, overwrite: true});
    }
    if (d) toast('Saved: ' + d.path);
    return;
  }
};

// undo / redo (server-side snapshot history, shared by every window and MCP)
async function step(dir) {
  const r = await edit('/api/' + dir);
  if (r) toast(r.msg);
}
$('undo').onclick = () => step('undo');
$('redo').onclick = () => step('redo');
addEventListener('keydown', (e) => {
  if (!(e.ctrlKey || e.metaKey) || ['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement?.tagName)) return;
  const k = e.key.toLowerCase();
  if (k === 'z' && !e.shiftKey) {
    e.preventDefault();
    step('undo');
  } else if ((k === 'z' && e.shiftKey) || k === 'y') {
    e.preventDefault();
    step('redo');
  }
});

// live updates: browser, MCP and other tabs all edit the same session
let es, beat, again; // beat: the last ping (one every 15 s) or the start of the stream; again = timer of the next try
function connect() {
  es?.close();
  clearTimeout(again);
  beat = Date.now();
  es = new EventSource('/api/events');
  es.addEventListener('state', (e) => apply(JSON.parse(e.data)));
  es.addEventListener('ping', () => (beat = Date.now()));
  es.onerror = () => {
    es.close();
    again = setTimeout(connect, 2000);
  };
}
connect();
// a stream that died while the phone slept or changed its network gives no error for minutes; a new one sends the state at once
let hidden = 0;
document.addEventListener('visibilitychange', () => {
  if (document.hidden) hidden = Date.now();
  else if (Date.now() - hidden > 20000) connect();
});
addEventListener('online', connect);
setInterval(() => Date.now() - beat > 40000 && connect(), 10000);
