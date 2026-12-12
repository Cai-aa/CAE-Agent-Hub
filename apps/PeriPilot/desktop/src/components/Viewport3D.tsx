import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import {
  Play,
  Pause,
  SkipBack,
  SkipForward,
  Box,
  Layers,
  Focus,
  Maximize2,
  Palette,
} from 'lucide-react';
import { decodeFloat32B64 } from '../api';
import type { RunFrameData, RunFramesMeta, SnapshotGeometry } from '../types';

interface Viewport3DProps {
  theme: 'dark' | 'light';
  runMeta: RunFramesMeta | null;
  snapshotGeom: SnapshotGeometry | null;
  currentStep: number;
  onStepChange: (step: number) => void;
  frameData: RunFrameData | null;
  isPlaying: boolean;
  onTogglePlay: () => void;
  playSpeed: number;
  onChangeSpeed: (s: number) => void;
  loading?: boolean;
}

type FieldMode = 'damage' | 'displacement' | 'regions';
type ColormapName = 'cool_warm' | 'rainbow' | 'viridis';
type RenderStyle = 'cubes' | 'spheres' | 'points';

// Authentic ParaView colormaps in sRGB [0..1]
const COLORMAP_STOPS: Record<ColormapName, Array<[number, number, number]>> = {
  // ParaView default "Cool to Warm" (Kenneth Moreland 2009)
  cool_warm: [
    [0.231, 0.298, 0.753],
    [0.349, 0.467, 0.890],
    [0.482, 0.624, 0.976],
    [0.620, 0.745, 1.000],
    [0.753, 0.831, 0.961],
    [0.867, 0.867, 0.867],
    [0.949, 0.792, 0.710],
    [0.969, 0.659, 0.537],
    [0.933, 0.518, 0.408],
    [0.839, 0.322, 0.267],
    [0.706, 0.016, 0.149],
  ],
  // ParaView "Rainbow / Jet"
  rainbow: [
    [0.0, 0.0, 0.56],
    [0.0, 0.25, 0.95],
    [0.0, 0.72, 0.95],
    [0.10, 0.86, 0.52],
    [0.70, 0.95, 0.15],
    [1.00, 0.76, 0.00],
    [0.96, 0.32, 0.05],
    [0.72, 0.02, 0.08],
  ],
  // ParaView "Viridis"
  viridis: [
    [0.267, 0.005, 0.329],
    [0.282, 0.141, 0.458],
    [0.254, 0.265, 0.530],
    [0.207, 0.372, 0.553],
    [0.164, 0.471, 0.558],
    [0.128, 0.567, 0.551],
    [0.135, 0.659, 0.518],
    [0.267, 0.749, 0.441],
    [0.478, 0.821, 0.318],
    [0.741, 0.873, 0.150],
    [0.993, 0.906, 0.144],
  ],
};

const COLORMAP_LABELS: Record<ColormapName, string> = {
  cool_warm: 'ParaView 蓝红',
  rainbow: 'ParaView 彩虹',
  viridis: 'Viridis',
};

function sampleColormapSRGB(name: ColormapName, t: number): [number, number, number] {
  const stops = COLORMAP_STOPS[name];
  const v = Math.max(0, Math.min(1, t));
  const scaled = v * (stops.length - 1);
  const i0 = Math.floor(scaled);
  const i1 = Math.min(stops.length - 1, i0 + 1);
  const f = scaled - i0;
  const c0 = stops[i0];
  const c1 = stops[i1];
  return [
    c0[0] + (c1[0] - c0[0]) * f,
    c0[1] + (c1[1] - c0[1]) * f,
    c0[2] + (c1[2] - c0[2]) * f,
  ];
}

function colormapCssGradient(name: ColormapName): string {
  const stops = COLORMAP_STOPS[name];
  // Top = 1.0, Bottom = 0.0
  const reversed = [...stops].reverse();
  const cssStops = reversed.map(
    ([r, g, b]) => `rgb(${Math.round(r * 255)}, ${Math.round(g * 255)}, ${Math.round(b * 255)})`
  );
  return `linear-gradient(to bottom, ${cssStops.join(', ')})`;
}

const REGION_COLORS: Array<[number, number, number]> = [
  [0.14, 0.78, 0.95],
  [0.96, 0.65, 0.14],
  [0.65, 0.55, 0.98],
  [0.16, 0.85, 0.55],
];

const MAX_INSTANCED_POINTS = 45000;

export const Viewport3D: React.FC<Viewport3DProps> = ({
  theme,
  runMeta,
  snapshotGeom,
  currentStep,
  onStepChange,
  frameData,
  isPlaying,
  onTogglePlay,
  playSpeed,
  onChangeSpeed,
  loading,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const sceneRef = useRef<THREE.Scene | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const rendererRef = useRef<THREE.WebGLRenderer | null>(null);
  const instancedRef = useRef<THREE.InstancedMesh | null>(null);
  const pointsObjRef = useRef<THREE.Points | null>(null);
  const overlaysRef = useRef<THREE.Group | null>(null);
  const basePosRef = useRef<Float32Array>(new Float32Array(0));
  const centerRef = useRef<THREE.Vector3>(new THREE.Vector3());
  const spanRef = useRef<number>(0.06);

  const [fieldMode, setFieldMode] = useState<FieldMode>('damage');
  const [colormap, setColormap] = useState<ColormapName>('cool_warm');
  const [renderStyle, setRenderStyle] = useState<RenderStyle>('cubes');
  const [dispScale, setDispScale] = useState<number>(1);
  const [showPrecrack, setShowPrecrack] = useState<boolean>(true);
  const [highlightCrackOnly, setHighlightCrackOnly] = useState<boolean>(false);

  const activeGeom = useMemo(() => {
    if (runMeta) {
      return {
        nPoints: runMeta.num_nodes,
        positions_b64: runMeta.positions_b64,
        bbox: runMeta.bbox,
        h: runMeta.h,
        horizon: runMeta.horizon,
        regions: runMeta.regions,
        precrack: runMeta.precrack,
        hasDamage: runMeta.has_damage,
        isPostRun: true,
      };
    }
    if (snapshotGeom) {
      return {
        nPoints: snapshotGeom.n_points,
        positions_b64: snapshotGeom.positions_b64,
        bbox: snapshotGeom.bbox,
        h: snapshotGeom.h,
        horizon: snapshotGeom.horizon,
        regions: snapshotGeom.regions,
        precrack: snapshotGeom.precrack,
        hasDamage: false,
        isPostRun: false,
      };
    }
    return null;
  }, [runMeta, snapshotGeom]);

  useEffect(() => {
    if (!activeGeom) return;
    if (activeGeom.isPostRun && activeGeom.hasDamage) {
      setFieldMode('damage');
    } else if (activeGeom.isPostRun) {
      setFieldMode('displacement');
    } else {
      setFieldMode('regions');
    }
  }, [activeGeom?.isPostRun, activeGeom?.hasDamage, activeGeom?.nPoints]);

  // Initialize Three.js scene with soft ParaView-style 3-point lighting
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(theme === 'dark' ? '#0b1120' : '#edf2f7');

    // Soft studio lighting matching ParaView headlight + rim fill
    const ambient = new THREE.AmbientLight(0xffffff, 0.72);
    scene.add(ambient);
    const keyLight = new THREE.DirectionalLight(0xffffff, 0.65);
    keyLight.position.set(1.2, 1.5, 2.2);
    scene.add(keyLight);
    const fillLight = new THREE.DirectionalLight(0xdbeafe, 0.32);
    fillLight.position.set(-1.5, -1.0, -1.2);
    scene.add(fillLight);

    const camera = new THREE.PerspectiveCamera(38, el.clientWidth / Math.max(el.clientHeight, 1), 1e-5, 100);
    camera.position.set(0, 0, 0.12);

    const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.NoToneMapping;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(el.clientWidth, el.clientHeight);
    el.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;

    const overlays = new THREE.Group();
    scene.add(overlays);

    sceneRef.current = scene;
    cameraRef.current = camera;
    controlsRef.current = controls;
    rendererRef.current = renderer;
    overlaysRef.current = overlays;

    let rafId = 0;
    const animate = () => {
      rafId = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    const ro = new ResizeObserver(() => {
      if (!el) return;
      const w = el.clientWidth;
      const h = Math.max(el.clientHeight, 1);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
    });
    ro.observe(el);

    return () => {
      cancelAnimationFrame(rafId);
      ro.disconnect();
      controls.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === el) {
        el.removeChild(renderer.domElement);
      }
    };
  }, []);

  useEffect(() => {
    if (sceneRef.current) {
      sceneRef.current.background = new THREE.Color(theme === 'dark' ? '#0b1120' : '#edf2f7');
    }
  }, [theme]);

  const setCameraPreset = (preset: 'xy' | 'iso' | 'crack') => {
    const cam = cameraRef.current;
    const ctrl = controlsRef.current;
    if (!cam || !ctrl) return;
    const c = centerRef.current;
    const span = spanRef.current;
    if (preset === 'xy') {
      cam.position.set(c.x, c.y, c.z + span * 1.6);
      ctrl.target.copy(c);
    } else if (preset === 'iso') {
      cam.position.set(c.x + span * 0.95, c.y - span * 0.9, c.z + span * 1.15);
      ctrl.target.copy(c);
    } else {
      cam.position.set(c.x, c.y, c.z + span * 0.72);
      ctrl.target.copy(c);
    }
    cam.lookAt(ctrl.target);
    ctrl.update();
  };

  // Build InstancedMesh (ParaView solid cubes/spheres) or Points when geometry/renderStyle changes
  useEffect(() => {
    const scene = sceneRef.current;
    const overlays = overlaysRef.current;
    if (!scene || !overlays) return;

    if (instancedRef.current) {
      scene.remove(instancedRef.current);
      instancedRef.current.geometry.dispose();
      (instancedRef.current.material as THREE.Material).dispose();
      instancedRef.current = null;
    }
    if (pointsObjRef.current) {
      scene.remove(pointsObjRef.current);
      pointsObjRef.current.geometry.dispose();
      (pointsObjRef.current.material as THREE.Material).dispose();
      pointsObjRef.current = null;
    }
    while (overlays.children.length > 0) {
      const child = overlays.children[0];
      overlays.remove(child);
      if ((child as any).geometry) (child as any).geometry.dispose();
      if ((child as any).material) (child as any).material.dispose();
    }

    if (!activeGeom || !activeGeom.positions_b64) return;

    const basePos = decodeFloat32B64(activeGeom.positions_b64);
    basePosRef.current = basePos;
    const n = Math.floor(basePos.length / 3);

    const [lo, hi] = activeGeom.bbox;
    const cx = (lo[0] + hi[0]) * 0.5;
    const cy = (lo[1] + hi[1]) * 0.5;
    const cz = (lo[2] + hi[2]) * 0.5;
    const sx = hi[0] - lo[0];
    const sy = hi[1] - lo[1];
    const sz = hi[2] - lo[2];
    const span = Math.max(sx, sy, sz, activeGeom.h * 4, 1e-3);
    centerRef.current.set(cx, cy, cz);
    spanRef.current = span;

    // Estimate effective cell spacing cleanly (handles both Text File and Exodus meshes)
    const hEff = activeGeom.h > 0 && activeGeom.h < span * 0.5 ? activeGeom.h : span / Math.max(Math.cbrt(n), 4);
    const useInstanced = renderStyle !== 'points' && n <= MAX_INSTANCED_POINTS && n > 0;

    const initColor = new THREE.Color().setRGB(0.231, 0.298, 0.753, THREE.SRGBColorSpace);

    if (useInstanced) {
      const cellSize = n <= 10 ? span * 0.14 : hEff * 0.96;
      const cellGeo =
        renderStyle === 'spheres'
          ? new THREE.SphereGeometry(cellSize * 0.56, n > 12000 ? 6 : 10, n > 12000 ? 5 : 8)
          : new THREE.BoxGeometry(cellSize, cellSize, cellSize);
      const cellMat = new THREE.MeshLambertMaterial({ color: 0xffffff });
      const mesh = new THREE.InstancedMesh(cellGeo, cellMat, n);
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);

      const dummy = new THREE.Object3D();
      for (let i = 0; i < n; i += 1) {
        dummy.position.set(basePos[i * 3], basePos[i * 3 + 1], basePos[i * 3 + 2]);
        dummy.updateMatrix();
        mesh.setMatrixAt(i, dummy.matrix);
        mesh.setColorAt(i, initColor);
      }
      mesh.instanceMatrix.needsUpdate = true;
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
      scene.add(mesh);
      instancedRef.current = mesh;
    } else {
      const geom = new THREE.BufferGeometry();
      geom.setAttribute('position', new THREE.BufferAttribute(new Float32Array(basePos), 3));
      const colors = new Float32Array(n * 3);
      for (let i = 0; i < n; i += 1) {
        colors[i * 3] = initColor.r;
        colors[i * 3 + 1] = initColor.g;
        colors[i * 3 + 2] = initColor.b;
      }
      geom.setAttribute('color', new THREE.BufferAttribute(colors, 3));
      const ptSize = n <= 10 ? span * 0.14 : Math.max(hEff * 1.45, span * 0.01);
      const mat = new THREE.PointsMaterial({
        size: ptSize,
        vertexColors: true,
        sizeAttenuation: true,
      });
      const pts = new THREE.Points(geom, mat);
      scene.add(pts);
      pointsObjRef.current = pts;
    }

    // Subtle bounding box
    const boxGeom = new THREE.BoxGeometry(Math.max(sx, hEff), Math.max(sy, hEff), Math.max(sz, hEff));
    const edges = new THREE.EdgesGeometry(boxGeom);
    const boxLine = new THREE.LineSegments(
      edges,
      new THREE.LineBasicMaterial({ color: theme === 'dark' ? 0x334155 : 0x94a3b8, transparent: true, opacity: 0.35 })
    );
    boxLine.position.set(cx, cy, cz);
    overlays.add(boxLine);
    boxGeom.dispose();

    if (n === 2) {
      const bondGeom = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(basePos[0], basePos[1], basePos[2]),
        new THREE.Vector3(basePos[3], basePos[4], basePos[5]),
      ]);
      overlays.add(new THREE.Line(bondGeom, new THREE.LineBasicMaterial({ color: 0x38bdf8 })));
    }

    if (activeGeom.precrack) {
      const p = activeGeom.precrack.plane;
      const w = Math.max(p.x1 - p.x0, hEff);
      const d = Math.max(p.z1 - p.z0, hEff * 2);
      const planeGeom = new THREE.PlaneGeometry(w, d);
      const planeMat = new THREE.MeshBasicMaterial({
        color: 0xef4444,
        transparent: true,
        opacity: 0.34,
        side: THREE.DoubleSide,
      });
      const planeMesh = new THREE.Mesh(planeGeom, planeMat);
      planeMesh.rotation.x = Math.PI / 2;
      planeMesh.position.set((p.x0 + p.x1) * 0.5, p.y0, (p.z0 + p.z1) * 0.5);
      planeMesh.name = 'precrack-overlay';
      overlays.add(planeMesh);

      if (activeGeom.precrack.severed_segments_b64) {
        const segArr = decodeFloat32B64(activeGeom.precrack.severed_segments_b64);
        if (segArr.length >= 6) {
          const segGeom = new THREE.BufferGeometry();
          segGeom.setAttribute('position', new THREE.BufferAttribute(segArr, 3));
          const segLines = new THREE.LineSegments(
            segGeom,
            new THREE.LineBasicMaterial({ color: 0xfb7185, transparent: true, opacity: 0.55 })
          );
          segLines.name = 'precrack-overlay';
          overlays.add(segLines);
        }
      }
    }

    // Use isometric view by default for true 3D objects (e.g. sphere impacting disk), XY for thin plates
    setCameraPreset(sz > Math.max(sx, sy) * 0.25 ? 'iso' : 'xy');
  }, [activeGeom, theme, renderStyle]);

  useEffect(() => {
    const overlays = overlaysRef.current;
    if (!overlays) return;
    overlays.children.forEach((ch) => {
      if (ch.name === 'precrack-overlay') ch.visible = showPrecrack;
    });
  }, [showPrecrack]);

  // Update deformed positions & exact sRGB-converted ParaView colors
  useEffect(() => {
    if (!activeGeom) return;
    const mesh = instancedRef.current;
    const pts = pointsObjRef.current;
    if (!mesh && !pts) return;

    const basePos = basePosRef.current;
    const n = Math.floor(basePos.length / 3);
    if (n === 0) return;

    const disp = frameData?.displacement_b64 ? decodeFloat32B64(frameData.displacement_b64) : null;
    const dmg = frameData?.damage_b64 ? decodeFloat32B64(frameData.damage_b64) : null;
    const scale = n <= 10 ? Math.max(dispScale * 200, 1) : dispScale;

    // Precompute region map if needed
    let regionColors: Map<number, [number, number, number]> | null = null;
    if (fieldMode === 'regions' || (!dmg && fieldMode === 'damage')) {
      regionColors = new Map();
      (activeGeom.regions || []).forEach((reg, idx) => {
        const rgb = REGION_COLORS[idx % REGION_COLORS.length];
        for (const ptIdx of reg.indices) {
          regionColors!.set(ptIdx, rgb);
        }
      });
    }

    let umax = 1e-12;
    if (fieldMode === 'displacement' && disp && disp.length === n * 3) {
      for (let i = 0; i < n; i += 1) {
        const m = Math.hypot(disp[i * 3], disp[i * 3 + 1], disp[i * 3 + 2]);
        if (m > umax) umax = m;
      }
    }

    const tmpColor = new THREE.Color();
    const baseRegionRgb: [number, number, number] = theme === 'dark' ? [0.22, 0.34, 0.52] : [0.32, 0.45, 0.65];
    const dimRgb: [number, number, number] = theme === 'dark' ? [0.13, 0.17, 0.25] : [0.84, 0.87, 0.92];

    const computeSRGB = (i: number): [number, number, number] => {
      if (regionColors) {
        return regionColors.get(i) || baseRegionRgb;
      }
      if (fieldMode === 'damage' && dmg && dmg.length === n) {
        const d = dmg[i];
        if (highlightCrackOnly && d < 0.05) return dimRgb;
        return sampleColormapSRGB(colormap, d);
      }
      if (disp && disp.length === n * 3) {
        const m = Math.hypot(disp[i * 3], disp[i * 3 + 1], disp[i * 3 + 2]);
        return sampleColormapSRGB(colormap, m / umax);
      }
      return sampleColormapSRGB(colormap, 0);
    };

    if (mesh) {
      const mArr = mesh.instanceMatrix.array as Float32Array;
      for (let i = 0; i < n; i += 1) {
        const x = basePos[i * 3] + (disp && disp.length === n * 3 ? disp[i * 3] * scale : 0);
        const y = basePos[i * 3 + 1] + (disp && disp.length === n * 3 ? disp[i * 3 + 1] * scale : 0);
        const z = basePos[i * 3 + 2] + (disp && disp.length === n * 3 ? disp[i * 3 + 2] * scale : 0);
        const off = i * 16;
        // Translation columns of identity matrix (fast path: no allocation)
        mArr[off + 12] = x;
        mArr[off + 13] = y;
        mArr[off + 14] = z;

        const [r, g, b] = computeSRGB(i);
        tmpColor.setRGB(r, g, b, THREE.SRGBColorSpace);
        mesh.setColorAt(i, tmpColor);
      }
      mesh.instanceMatrix.needsUpdate = true;
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    } else if (pts) {
      const posAttr = pts.geometry.getAttribute('position') as THREE.BufferAttribute;
      const colAttr = pts.geometry.getAttribute('color') as THREE.BufferAttribute;
      const posArr = posAttr.array as Float32Array;
      const colArr = colAttr.array as Float32Array;

      for (let i = 0; i < n; i += 1) {
        posArr[i * 3] = basePos[i * 3] + (disp && disp.length === n * 3 ? disp[i * 3] * scale : 0);
        posArr[i * 3 + 1] = basePos[i * 3 + 1] + (disp && disp.length === n * 3 ? disp[i * 3 + 1] * scale : 0);
        posArr[i * 3 + 2] = basePos[i * 3 + 2] + (disp && disp.length === n * 3 ? disp[i * 3 + 2] * scale : 0);

        const [r, g, b] = computeSRGB(i);
        tmpColor.setRGB(r, g, b, THREE.SRGBColorSpace);
        colArr[i * 3] = tmpColor.r;
        colArr[i * 3 + 1] = tmpColor.g;
        colArr[i * 3 + 2] = tmpColor.b;
      }
      posAttr.needsUpdate = true;
      colAttr.needsUpdate = true;
    }
  }, [frameData, fieldMode, colormap, dispScale, highlightCrackOnly, activeGeom, theme, renderStyle]);

  const totalSteps = runMeta?.num_steps || 0;
  const curTimeUs = ((frameData?.time ?? runMeta?.times?.[currentStep] ?? 0) * 1e6).toFixed(3);
  const maxD = frameData?.stats?.damage_max;

  return (
    <section className="panel viewport-panel">
      <div className="panel-header">
        <div className="panel-title">
          <Box size={14} />
          <span>3D 物理场视口</span>
          {activeGeom && (
            <span className="badge badge-info mono">
              {activeGeom.nPoints.toLocaleString()} pts · h={(activeGeom.h * 1e3).toFixed(2)} mm
            </span>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <div className="tabs">
            <button
              className={`tab-btn ${fieldMode === 'damage' ? 'active' : ''}`}
              onClick={() => setFieldMode('damage')}
              disabled={!activeGeom?.hasDamage}
            >
              Damage
            </button>
            <button
              className={`tab-btn ${fieldMode === 'displacement' ? 'active' : ''}`}
              onClick={() => setFieldMode('displacement')}
              disabled={!runMeta}
            >
              |u| 位移
            </button>
            <button
              className={`tab-btn ${fieldMode === 'regions' ? 'active' : ''}`}
              onClick={() => setFieldMode('regions')}
            >
              <Layers size={11} /> 边界
            </button>
          </div>

          <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border)',
              borderRadius: 6,
              padding: '2px 6px',
            }}
            title="切换 ParaView 配色方案"
          >
            <Palette size={11} style={{ color: 'var(--text-muted)' }} />
            <select
              value={colormap}
              onChange={(e) => setColormap(e.target.value as ColormapName)}
              style={{
                background: 'transparent',
                border: 'none',
                color: 'var(--text-primary)',
                fontSize: 11,
                outline: 'none',
                cursor: 'pointer',
              }}
            >
              {(['cool_warm', 'rainbow', 'viridis'] as ColormapName[]).map((cm) => (
                <option key={cm} value={cm} style={{ background: 'var(--bg-panel)', color: 'var(--text-primary)' }}>
                  {COLORMAP_LABELS[cm]}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      <div className="viewport-canvas-wrap">
        <div ref={containerRef} style={{ width: '100%', height: '100%' }} />

        {!activeGeom && !loading && (
          <div
            style={{
              position: 'absolute',
              inset: 0,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              color: 'var(--text-muted)',
              padding: 20,
              textAlign: 'center',
            }}
          >
            <Box size={32} style={{ opacity: 0.45, marginBottom: 8 }} />
            <div style={{ fontWeight: 600, color: 'var(--text-secondary)' }}>暂无 Exodus 场数据</div>
            <div style={{ fontSize: 12, marginTop: 4 }}>编译并求解后，将在此按 ParaView 实体单元与配色渲染 3D 物理场。</div>
          </div>
        )}

        {activeGeom && (
          <div className="viewport-hud mono">
            <div>
              δ = {(activeGeom.horizon * 1e3).toFixed(3)} mm (m = {(activeGeom.horizon / activeGeom.h).toFixed(3)})
            </div>
            {runMeta ? (
              <>
                <div>
                  Step {currentStep} / {totalSteps - 1} · t = {curTimeUs} µs
                </div>
                {maxD !== undefined && (
                  <div>
                    max(D) = {maxD.toFixed(4)} · D&gt;0.5: {frameData?.stats?.damaged_gt05 ?? 0} pts
                  </div>
                )}
              </>
            ) : (
              <div>Pre-run Read-back · Severed bonds: {activeGeom.precrack?.n_severed_bonds ?? 0}</div>
            )}
          </div>
        )}

        {activeGeom && fieldMode !== 'regions' && (
          <div className="colorbar-overlay mono">
            <span>{fieldMode === 'damage' ? '1.00' : 'max'}</span>
            <div
              className="colorbar-gradient"
              style={{ background: colormapCssGradient(colormap) }}
            />
            <span>{fieldMode === 'damage' ? '0.00' : '0.0'}</span>
            <span style={{ marginTop: 3, fontWeight: 700 }}>{fieldMode === 'damage' ? 'D' : '|u|'}</span>
          </div>
        )}

        {activeGeom && (
          <div style={{ position: 'absolute', left: 10, bottom: 10, display: 'flex', gap: 5, flexWrap: 'wrap' }}>
            <button className="icon-btn" onClick={() => setCameraPreset('xy')} title="XY 正视图">
              <Maximize2 size={11} /> XY
            </button>
            <button className="icon-btn" onClick={() => setCameraPreset('iso')} title="3D 等轴测">
              3D
            </button>
            <button className="icon-btn" onClick={() => setCameraPreset('crack')} title="聚焦中心区域">
              <Focus size={11} /> 聚焦
            </button>
            <div className="tabs" style={{ background: 'var(--bg-panel)', border: '1px solid var(--border)' }}>
              <button
                className={`tab-btn ${renderStyle === 'cubes' ? 'active' : ''}`}
                onClick={() => setRenderStyle('cubes')}
                title="ParaView 实体单元视图（密排立方体）"
              >
                实体块
              </button>
              <button
                className={`tab-btn ${renderStyle === 'spheres' ? 'active' : ''}`}
                onClick={() => setRenderStyle('spheres')}
                title="ParaView 球体粒子视图"
              >
                球体
              </button>
              <button
                className={`tab-btn ${renderStyle === 'points' ? 'active' : ''}`}
                onClick={() => setRenderStyle('points')}
                title="轻量点云"
              >
                点云
              </button>
            </div>
            {activeGeom.precrack && (
              <button
                className={`icon-btn ${showPrecrack ? 'primary' : ''}`}
                onClick={() => setShowPrecrack((v) => !v)}
              >
                预裂纹面
              </button>
            )}
            {fieldMode === 'damage' && (
              <button
                className={`icon-btn ${highlightCrackOnly ? 'primary' : ''}`}
                onClick={() => setHighlightCrackOnly((v) => !v)}
              >
                仅高亮裂纹
              </button>
            )}
          </div>
        )}
      </div>

      {runMeta && totalSteps > 1 && (
        <div className="playback-bar">
          <button className="icon-btn" onClick={() => onStepChange(0)} title="首帧">
            <SkipBack size={13} />
          </button>
          <button className="icon-btn primary" onClick={onTogglePlay} title="播放 / 暂停">
            {isPlaying ? <Pause size={13} /> : <Play size={13} />}
            <span>{isPlaying ? '暂停' : '播放'}</span>
          </button>
          <button className="icon-btn" onClick={() => onStepChange(totalSteps - 1)} title="末帧">
            <SkipForward size={13} />
          </button>

          <input
            type="range"
            min={0}
            max={totalSteps - 1}
            value={currentStep}
            onChange={(e) => onStepChange(Number(e.target.value))}
            style={{ flex: 1, minWidth: 110 }}
          />

          <span className="mono" style={{ fontSize: 11.5, color: 'var(--text-secondary)', minWidth: 88 }}>
            {curTimeUs} µs
          </span>

          <select
            value={playSpeed}
            onChange={(e) => onChangeSpeed(Number(e.target.value))}
            style={{
              background: 'var(--bg-panel)',
              color: 'var(--text-primary)',
              border: '1px solid var(--border)',
              borderRadius: 6,
              padding: '3px 6px',
              fontSize: 11.5,
            }}
          >
            <option value={1}>1× 步进</option>
            <option value={2}>2× 步进</option>
            <option value={4}>4× 步进</option>
          </select>

          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 11, color: 'var(--text-muted)' }}>
            <span>变形×{dispScale}</span>
            <input
              type="range"
              min={0}
              max={20}
              step={1}
              value={dispScale}
              onChange={(e) => setDispScale(Number(e.target.value))}
              style={{ width: 64 }}
            />
          </label>
        </div>
      )}
    </section>
  );
};
