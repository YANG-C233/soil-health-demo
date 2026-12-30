// 大屏三维地图源码（Three.js 0.160 + OrbitControls + EffectComposer/UnrealBloomPass）
// 打包产物：assets/soil_map_three.bundle.js
// 重新打包：见同目录 BUILD.md
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';

const MAP_WIDTH = 8.6;
const EXTRUDE_DEPTH = 0.14;
const SURFACE_Y = EXTRUDE_DEPTH;
const TERRAIN_OFFSET = 0.02;
const TERRAIN_RELIEF = 0.86;
const ELEVATION_POWER = 1.0;
const REGION_HOVER_LIFT = 0.15;
const PHOTO_BOARD_SCALE = 2;
const PHOTO_BOARD_BRIGHTNESS = 0xc7c7c7;

function normalizeRegion(name) {
  return String(name == null ? '' : name).replace(
    /(黎族苗族自治县|黎族自治县|苗族自治县|市|县|区)$/,
    ''
  );
}

function phColor(ph) {
  if (ph == null || Number.isNaN(Number(ph))) return '#7c9bb0';
  if (ph < 4.5) return '#ff5266';
  if (ph < 5.0) return '#ffb03a';
  if (ph < 5.5) return '#f5d64e';
  if (ph < 6.0) return '#3ddc97';
  return '#2dd4bf';
}

function mean(values) {
  const arr = (values || []).filter((v) => v != null && !Number.isNaN(Number(v)));
  if (!arr.length) return null;
  return arr.reduce((a, b) => a + Number(b), 0) / arr.length;
}

function eachRing(geometry, fn) {
  const polygons =
    geometry.type === 'Polygon'
      ? [geometry.coordinates]
      : geometry.type === 'MultiPolygon'
        ? geometry.coordinates
        : [];
  polygons.forEach((poly) => poly.forEach((ring, ringIndex) => fn(ring, ringIndex)));
}

function createSoftTexture(stops, size = 256) {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext('2d');
  const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  stops.forEach(([offset, color]) => g.addColorStop(offset, color));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function createEnvironmentTexture() {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 256;
  const ctx = canvas.getContext('2d');
  const g = ctx.createLinearGradient(0, 0, 0, 256);
  g.addColorStop(0, '#0d4a5f');
  g.addColorStop(0.42, '#062330');
  g.addColorStop(1, '#01070c');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 512, 256);

  const glow = ctx.createRadialGradient(360, 60, 0, 360, 60, 120);
  glow.addColorStop(0, 'rgba(120, 240, 255, .85)');
  glow.addColorStop(1, 'rgba(120, 240, 255, 0)');
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, 512, 256);

  const tex = new THREE.CanvasTexture(canvas);
  tex.mapping = THREE.EquirectangularReflectionMapping;
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function createRegion(region, feature, materials) {
  const info = {
    name: region,
    meshes: [],
    lines: [],
    topMaterial: materials.top,
    sideMaterial: materials.side,
    lineMaterials: [],
    active: false,
    dim: false
  };
  if (!feature) return info;

  const shapes = [];
  const geometry = feature.geometry;
  const polygons =
    geometry.type === 'Polygon'
      ? [geometry.coordinates]
      : geometry.type === 'MultiPolygon'
        ? geometry.coordinates
        : [];

  polygons.forEach((poly) => {
    const shape = new THREE.Shape();
    poly[0].forEach(([lon, lat], i) => {
      const x = materials.projection.x(lon);
      const y = materials.projection.y(lat);
      if (i === 0) shape.moveTo(x, y);
      else shape.lineTo(x, y);
    });
    shape.closePath();
    poly.slice(1).forEach((hole) => {
      const path = new THREE.Path();
      hole.forEach(([lon, lat], i) => {
        const x = materials.projection.x(lon);
        const y = materials.projection.y(lat);
        if (i === 0) path.moveTo(x, y);
        else path.lineTo(x, y);
      });
      path.closePath();
      shape.holes.push(path);
    });
    shapes.push(shape);
  });

  shapes.forEach((shape) => {
    const geo = new THREE.ExtrudeGeometry(shape, {
      depth: EXTRUDE_DEPTH,
      bevelEnabled: false,
      curveSegments: 1,
      steps: 1
    });
    const mesh = new THREE.Mesh(geo, [info.topMaterial, info.sideMaterial]);
    mesh.rotation.x = -Math.PI / 2;
    mesh.userData.region = region;
    mesh.matrixAutoUpdate = false;
    mesh.updateMatrix();
    info.meshes.push(mesh);
  });

  eachRing(geometry, (ring, ringIndex) => {
    const pts = [];
    ring.forEach(([lon, lat]) => {
      pts.push(
        new THREE.Vector3(
          materials.projection.x(lon),
          materials.lineY(lon, lat),
          -materials.projection.y(lat)
        )
      );
    });
    const lineGeo = new THREE.BufferGeometry().setFromPoints(pts);
    const lineMat = new THREE.LineBasicMaterial({
      color: 0x6fe9ff,
      transparent: true,
      opacity: 0.4,
      blending: THREE.AdditiveBlending,
      depthWrite: false
    });
    const line = new THREE.Line(lineGeo, lineMat);
    line.userData.region = region;
    line.userData.ringIndex = ringIndex;
    info.lines.push(line);
    info.lineMaterials.push(lineMat);
  });

  return info;
}

export function createSoilMap(opts) {
  const container = opts.container;
  const labelsEl = opts.labelsEl;
  const tipEl = opts.tipEl;
  const geo = opts.geo;
  const callbacks = {
    selectSite: opts.onSelectSite || function () {},
    selectRegion: opts.onSelectRegion || function () {}
  };

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
  } catch (err) {
    container.innerHTML = '<div class="empty">当前浏览器不支持 WebGL，无法显示三维地图</div>';
    return null;
  }

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2.0));
  renderer.setClearColor(0x03101a, 1);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.08;
  renderer.domElement.style.width = '100%';
  renderer.domElement.style.height = '100%';
  renderer.domElement.style.display = 'block';
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
  camera.position.set(0, 6.7, 9.6);
  const DEFAULT_CAMERA_POS = new THREE.Vector3(0, 6.7, 9.6);
  const DEFAULT_CAMERA_TARGET = new THREE.Vector3(0, 1.1, 0);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(0, 1.1, 0);
  controls.enableDamping = true;
  controls.dampingFactor = 0.06;
  controls.enablePan = false;
  controls.enableZoom = opts.enableZoom !== false;
  controls.minDistance = 7.5;
  controls.maxDistance = 22;
  controls.minPolarAngle = 0.42;
  controls.maxPolarAngle = 1.28;
  controls.autoRotate = true;
  let rotateSpeed = 0.34;
  let autoRotateEnabled = true;
  let hoverPaused = false;
  controls.autoRotateSpeed = rotateSpeed;
  controls.update();

  let viewOffsetX = 0;
  let viewOffsetY = 0;

  const envTex = createEnvironmentTexture();
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromEquirectangular(envTex).texture;
  envTex.dispose();
  pmrem.dispose();

  const ambient = new THREE.AmbientLight(0x8bd9ff, 0.62);
  scene.add(ambient);
  const keyLight = new THREE.DirectionalLight(0x9be9ff, 2.4);
  keyLight.position.set(6, 11, 8);
  scene.add(keyLight);
  const rimLight = new THREE.DirectionalLight(0x2b7fff, 1.2);
  rimLight.position.set(-8, 5, -7);
  scene.add(rimLight);
  const warmLight = new THREE.PointLight(0x38d6ff, 14, 26, 2);
  warmLight.position.set(0, 4.6, 3.5);
  scene.add(warmLight);

  const glowTex = createSoftTexture(
    [
      [0, 'rgba(255,255,255,1)'],
      [0.22, 'rgba(255,255,255,.92)'],
      [0.52, 'rgba(255,255,255,.32)'],
      [1, 'rgba(255,255,255,0)']
    ],
    128
  );

  const worldGroup = new THREE.Group();
  scene.add(worldGroup);

  const platform = new THREE.Group();
  platform.position.y = 0.03;
  worldGroup.add(platform);

  const platformMat = new THREE.MeshBasicMaterial({
    color: 0x21c8e8,
    transparent: true,
    opacity: 0.26,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    side: THREE.DoubleSide
  });
  const ringDefs = [
    [3.55, 0.012, 0.18],
    [4.45, 0.01, 0.12],
    [5.35, 0.012, 0.09],
    [6.25, 0.01, 0.06]
  ];
  ringDefs.forEach(([radius, width, opacity], i) => {
    const mat = platformMat.clone();
    mat.opacity = opacity;
    const ring = new THREE.Mesh(new THREE.RingGeometry(radius, radius + width, 160), mat);
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = -0.01 * i;
    platform.add(ring);
  });

  const tickVertices = [];
  for (let i = 0; i < 120; i++) {
    const a = (i / 120) * Math.PI * 2;
    const r0 = 6.5;
    const r1 = i % 10 === 0 ? 6.82 : 6.62;
    tickVertices.push(Math.cos(a) * r0, 0, Math.sin(a) * r0);
    tickVertices.push(Math.cos(a) * r1, 0, Math.sin(a) * r1);
  }
  const ticksGeo = new THREE.BufferGeometry();
  ticksGeo.setAttribute('position', new THREE.Float32BufferAttribute(tickVertices, 3));
  const ticks = new THREE.LineSegments(
    ticksGeo,
    new THREE.LineBasicMaterial({
      color: 0x45d9f3,
      transparent: true,
      opacity: 0.22,
      blending: THREE.AdditiveBlending,
      depthWrite: false
    })
  );
  platform.add(ticks);

  const waterUniforms = {
    uTime: { value: 0 },
    uCameraPos: { value: new THREE.Vector3() },
    uDeep: { value: new THREE.Color('#041a26') },
    uShallow: { value: new THREE.Color('#0c4359') },
    uLightDir: { value: new THREE.Vector3(0.45, 0.8, 0.4).normalize() },
    uOpacity: { value: 0.92 }
  };
  const waterMaterial = new THREE.ShaderMaterial({
    uniforms: waterUniforms,
    vertexShader: `
      varying vec2 vUv;
      varying vec3 vWorld;
      void main() {
        vUv = uv;
        vec4 worldPosition = modelMatrix * vec4(position, 1.0);
        vWorld = worldPosition.xyz;
        gl_Position = projectionMatrix * viewMatrix * worldPosition;
      }
    `,
    fragmentShader: `
      uniform float uTime;
      uniform vec3 uCameraPos;
      uniform vec3 uDeep;
      uniform vec3 uShallow;
      uniform vec3 uLightDir;
      uniform float uOpacity;
      varying vec2 vUv;
      varying vec3 vWorld;

      float waveHeight(vec2 p, float t) {
        float h = 0.0;
        h += sin(p.x * 1.1 + t * 0.65) * 0.50;
        h += sin(p.y * 1.4 - t * 0.50) * 0.32;
        h += sin((p.x + p.y) * 1.9 + t * 0.85) * 0.16;
        h += sin((p.x - p.y) * 2.7 - t * 1.10) * 0.08;
        return h;
      }

      void main() {
        vec2 p = vWorld.xz;
        float eps = 0.12;
        float hL = waveHeight(p - vec2(eps, 0.0), uTime);
        float hR = waveHeight(p + vec2(eps, 0.0), uTime);
        float hD = waveHeight(p - vec2(0.0, eps), uTime);
        float hU = waveHeight(p + vec2(0.0, eps), uTime);
        vec3 normal = normalize(vec3((hL - hR) * 2.2, 1.0, (hD - hU) * 2.2));

        vec3 viewDir = normalize(uCameraPos - vWorld);
        float fresnel = pow(1.0 - max(dot(normal, viewDir), 0.0), 2.0);
        float crest = smoothstep(0.1, 0.9, waveHeight(p, uTime) * 0.5 + 0.5);
        vec3 color = mix(uDeep, uShallow, 0.42 + 0.36 * fresnel + 0.18 * crest);

        vec3 halfDir = normalize(normalize(uLightDir) + viewDir);
        float spec = pow(max(dot(normal, halfDir), 0.0), 48.0);
        // 海面高光压低，避免水面反光抢走岛体与样点的视觉重心
        color += vec3(0.62, 0.88, 1.0) * spec * 0.45;

        float radial = length(vUv - 0.5) * 2.0;
        float alpha = smoothstep(1.0, 0.62, radial) * uOpacity;
        gl_FragColor = vec4(color, alpha);
      }
    `,
    transparent: true,
    depthWrite: false,
    side: THREE.DoubleSide
  });
  const water = new THREE.Mesh(new THREE.PlaneGeometry(26, 22, 1, 1), waterMaterial);
  water.rotation.x = -Math.PI / 2;
  water.position.y = 0.006;
  water.renderOrder = -5;
  worldGroup.add(water);

  platform.traverse((child) => {
    if (child.isMesh || child.isLineSegments) child.renderOrder = 2;
  });

  const starGeo = new THREE.BufferGeometry();
  const starPositions = [];
  const starColors = [];
  const starColor = new THREE.Color('#67e8f9');
  for (let i = 0; i < 180; i++) {
    const angle = Math.random() * Math.PI * 2;
    const radius = 5.5 + Math.random() * 11;
    starPositions.push(
      Math.cos(angle) * radius,
      Math.random() * 7.5 + 0.4,
      Math.sin(angle) * radius - 1.5
    );
    const shade = 0.35 + Math.random() * 0.55;
    starColors.push(starColor.r * shade, starColor.g * shade, starColor.b * shade);
  }
  starGeo.setAttribute('position', new THREE.Float32BufferAttribute(starPositions, 3));
  starGeo.setAttribute('color', new THREE.Float32BufferAttribute(starColors, 3));
  const stars = new THREE.Points(
    starGeo,
    new THREE.PointsMaterial({
      size: 0.06,
      map: glowTex,
      vertexColors: true,
      transparent: true,
      opacity: 0.55,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      alphaTest: 0.01
    })
  );
  worldGroup.add(stars);

  const features = (geo.features || []).map((feature) => {
    const name = normalizeRegion(feature.properties && feature.properties.name);
    if (feature.properties) feature.properties.name = name;
    return { name, feature };
  });
  let minLon = Infinity;
  let maxLon = -Infinity;
  let minLat = Infinity;
  let maxLat = -Infinity;
  features.forEach(({ feature }) => {
    eachRing(feature.geometry, (ring) => {
      ring.forEach(([lon, lat]) => {
        if (lon < minLon) minLon = lon;
        if (lon > maxLon) maxLon = lon;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
      });
    });
  });
  const centerLon = (minLon + maxLon) / 2;
  const centerLat = (minLat + maxLat) / 2;
  const cosLat = Math.cos((centerLat * Math.PI) / 180);
  const mapScale = MAP_WIDTH / ((maxLon - minLon) * cosLat);
  const mapHeight = (maxLat - minLat) * cosLat * mapScale;
  const projection = {
    x: (lon) => (lon - centerLon) * cosLat * mapScale,
    y: (lat) => (lat - centerLat) * cosLat * mapScale,
    mapWidth: MAP_WIDTH,
    mapHeight
  };

  if (opts.coastTexture) {
    const coastTex = new THREE.TextureLoader().load(opts.coastTexture);
    coastTex.colorSpace = THREE.NoColorSpace;
    const coastMat = new THREE.MeshBasicMaterial({
      map: coastTex,
      color: 0x2bd4f0,
      transparent: true,
      opacity: 0.32,
      blending: THREE.AdditiveBlending,
      depthWrite: false
    });
    const coast = new THREE.Mesh(
      new THREE.PlaneGeometry(projection.mapWidth, projection.mapHeight),
      coastMat
    );
    coast.rotation.x = -Math.PI / 2;
    coast.position.y = 0.016;
    coast.renderOrder = -4;
    worldGroup.add(coast);
  }

  const dem = opts.dem;
  const hasDem = Boolean(
    dem && Array.isArray(dem.values) && dem.cols > 1 && dem.rows > 1 && dem.bbox
  );
  const hasTerrainVisual = Boolean(hasDem && opts.terrainTexture && opts.maskTexture);
  const demCols = hasDem ? dem.cols : 0;
  const demRows = hasDem ? dem.rows : 0;
  const demValues = hasDem ? dem.values : null;
  const demMax = hasDem && dem.max ? dem.max : 1800;
  const demMinLon = hasDem ? dem.bbox[0] : minLon;
  const demMaxLon = hasDem ? dem.bbox[1] : maxLon;
  const demMinLat = hasDem ? dem.bbox[2] : minLat;
  const demMaxLat = hasDem ? dem.bbox[3] : maxLat;
  const regionNames =
    dem && Array.isArray(dem.region_names) && dem.region_names.length
      ? dem.region_names
      : features.map((f) => f.name);
  const demRegionIds =
    hasDem && Array.isArray(dem.region_ids) && dem.region_ids.length === demCols * demRows
      ? dem.region_ids
      : null;
  let terrainMesh = null;
  let terrainHoverUniforms = null;

  function elevationAt(lon, lat) {
    if (!hasDem) return 0;
    const u = (lon - demMinLon) / (demMaxLon - demMinLon);
    const v = (demMaxLat - lat) / (demMaxLat - demMinLat);
    if (u < 0 || u > 1 || v < 0 || v > 1) return 0;
    const fx = Math.max(0, Math.min(demCols - 1, u * (demCols - 1)));
    const fy = Math.max(0, Math.min(demRows - 1, v * (demRows - 1)));
    const x0 = Math.floor(fx);
    const y0 = Math.floor(fy);
    const x1 = Math.min(demCols - 1, x0 + 1);
    const y1 = Math.min(demRows - 1, y0 + 1);
    const wx = fx - x0;
    const wy = fy - y0;
    const v00 = demValues[y0 * demCols + x0];
    const v01 = demValues[y0 * demCols + x1];
    const v10 = demValues[y1 * demCols + x0];
    const v11 = demValues[y1 * demCols + x1];
    return (
      v00 * (1 - wx) * (1 - wy) +
      v01 * wx * (1 - wy) +
      v10 * (1 - wx) * wy +
      v11 * wx * wy
    );
  }

  function terrainHeightFromElevation(elev) {
    if (!hasTerrainVisual) return SURFACE_Y + TERRAIN_OFFSET;
    const t = Math.pow(Math.max(0, elev) / demMax, ELEVATION_POWER);
    return SURFACE_Y + TERRAIN_OFFSET + t * TERRAIN_RELIEF;
  }

  function terrainHeightAt(lon, lat) {
    return terrainHeightFromElevation(elevationAt(lon, lat));
  }

  if (hasTerrainVisual) {
    const geoTerrain = new THREE.BufferGeometry();
    const positions = new Float32Array(demCols * demRows * 3);
    const uvs = new Float32Array(demCols * demRows * 2);
    const regionIds = new Float32Array(demCols * demRows);
    let posIndex = 0;
    let uvIndex = 0;
    for (let j = 0; j < demRows; j++) {
      const lat = demMaxLat - (j / (demRows - 1)) * (demMaxLat - demMinLat);
      for (let i = 0; i < demCols; i++) {
        const lon = demMinLon + (i / (demCols - 1)) * (demMaxLon - demMinLon);
        positions[posIndex++] = projection.x(lon);
        positions[posIndex++] = terrainHeightFromElevation(demValues[j * demCols + i]);
        positions[posIndex++] = -projection.y(lat);
        uvs[uvIndex++] = i / (demCols - 1);
        uvs[uvIndex++] = j / (demRows - 1);
      }
    }
    for (let k = 0; k < regionIds.length; k++) {
      const rid = demRegionIds ? demRegionIds[k] : 255;
      regionIds[k] = rid >= 0 && rid < 255 ? rid : 255;
    }
    const indices = [];
    for (let j = 0; j < demRows - 1; j++) {
      for (let i = 0; i < demCols - 1; i++) {
        const a = j * demCols + i;
        const b = a + 1;
        const c = a + demCols;
        const d = c + 1;
        indices.push(a, c, b, b, c, d);
      }
    }
    geoTerrain.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geoTerrain.setAttribute("uv", new THREE.BufferAttribute(uvs, 2));
    geoTerrain.setAttribute("regionId", new THREE.BufferAttribute(regionIds, 1));
    geoTerrain.setIndex(indices);
    geoTerrain.computeVertexNormals();

    const loader = new THREE.TextureLoader();
    const terrainMap = loader.load(opts.terrainTexture);
    terrainMap.flipY = false;
    terrainMap.colorSpace = THREE.SRGBColorSpace;
    terrainMap.anisotropy = renderer.capabilities.getMaxAnisotropy();
    const terrainMask = loader.load(opts.maskTexture);
    terrainMask.flipY = false;
    terrainMask.colorSpace = THREE.NoColorSpace;
    terrainMask.anisotropy = renderer.capabilities.getMaxAnisotropy();
    const terrainMaterial = new THREE.MeshStandardMaterial({
      map: terrainMap,
      alphaMap: terrainMask,
      alphaTest: 0.5,
      transparent: false,
      roughness: 0.8,
      metalness: 0.12,
      envMapIntensity: 0.75,
      side: THREE.DoubleSide
    });
    terrainHoverUniforms = {
      region: { value: -1 },
      lift: { value: REGION_HOVER_LIFT }
    };
    terrainMaterial.onBeforeCompile = (shader) => {
      shader.uniforms.uHoverRegion = terrainHoverUniforms.region;
      shader.uniforms.uLift = terrainHoverUniforms.lift;
      shader.vertexShader =
        "attribute float regionId;\nuniform float uHoverRegion;\nuniform float uLift;\n" +
        shader.vertexShader;
      shader.vertexShader = shader.vertexShader.replace(
        "#include <begin_vertex>",
        "#include <begin_vertex>\nfloat hoverMatch = 1.0 - step(0.5, abs(regionId - uHoverRegion));\ntransformed.y += hoverMatch * uLift;"
      );
    };
    terrainMaterial.customProgramCacheKey = () => "soil-terrain-hover";
    terrainMesh = new THREE.Mesh(geoTerrain, terrainMaterial);
    terrainMesh.frustumCulled = false;
    worldGroup.add(terrainMesh);
  }

  const baseTopMaterial = new THREE.MeshPhysicalMaterial({
    color: new THREE.Color('#0a4658'),
    metalness: 0.36,
    roughness: 0.4,
    clearcoat: 0.75,
    clearcoatRoughness: 0.28,
    emissive: new THREE.Color('#052f3b'),
    emissiveIntensity: 0.55,
    transparent: true,
    opacity: 0.95,
    envMapIntensity: 0.85
  });
  const baseSideMaterial = new THREE.MeshStandardMaterial({
    color: new THREE.Color('#04212c'),
    metalness: 0.22,
    roughness: 0.62,
    emissive: new THREE.Color('#02161e'),
    emissiveIntensity: 0.42,
    transparent: true,
    opacity: 0.92
  });

  const regionInfo = new Map();
  features.forEach(({ name, feature }) => {
    const topMaterial = baseTopMaterial.clone();
    const sideMaterial = baseSideMaterial.clone();
    const info = createRegion(name, feature, {
      top: topMaterial,
      side: sideMaterial,
      projection,
      lineY: (lon, lat) => terrainHeightAt(lon, lat) + 0.035
    });
    info.meshes.forEach((mesh) => worldGroup.add(mesh));
    info.lines.forEach((line) => worldGroup.add(line));
    regionInfo.set(name, info);
  });

  function setHoveredRegion(regionId) {
    if (!hasTerrainVisual) return;
    let nextId = -1;
    if (
      Number.isFinite(regionId) &&
      regionId >= 0 &&
      regionId < regionNames.length &&
      regionInfo.has(regionNames[regionId])
    ) {
      nextId = regionId;
    }
    if (nextId === hoveredRegionId) return;
    hoveredRegionId = nextId;
    hoveredRegionName = nextId >= 0 ? regionNames[nextId] : "";
    if (terrainHoverUniforms) terrainHoverUniforms.region.value = nextId;
    regionInfo.forEach((info, name) => {
      const lift = name === hoveredRegionName ? REGION_HOVER_LIFT : 0;
      info.meshes.forEach((mesh) => {
        mesh.scale.z = 1 + lift / EXTRUDE_DEPTH;
        mesh.updateMatrix();
      });
      info.lines.forEach((line) => {
        line.position.y = lift;
      });
    });
    updateSitePoints(currentVisibleSites);
    updateHighlightSites();
    updateSelectedSite(currentSelectedSite, currentSites);
  }

  const regionLabels = new Map();
  const siteLabel = document.createElement('div');
  siteLabel.className = 'site-label';
  siteLabel.style.display = 'none';
  labelsEl.appendChild(siteLabel);
  const hoverRing = document.createElement('div');
  hoverRing.className = 'site-hover';
  labelsEl.appendChild(hoverRing);

  let sitePoints = null;
  let currentSites = [];
  let currentVisibleSites = [];
  let currentSelectedSite = null;
  let currentSelectedRegion = null;
  let currentHighlightSites = [];
  let highlightPoints = null;
  let cameraFly = null;
  let photoBoard = null;
  let photoBoardPhotoMaterial = null;
  let photoBoardTexture = null;
  let photoBoardSite = null;
  let photoBoardUrl = null;
  let photoBoardToken = 0;
  let photoBoardRegion = null;
  let photoBoardBaseY = 0;
  let hoveredSite = null;
  let screenSites = [];
  let selectedMarker = null;
  let selectedLabel = null;
  let selectedRing = null;
  let selectedOuter = null;
  let selectedBase = null;
  let hoveredRegionId = -1;
  let hoveredRegionName = "";
  const raycaster = new THREE.Raycaster();
  const pointerNdc = new THREE.Vector2();
  let lastRegionHoverCheck = 0;

  function makeRegionLabel(name) {
    const el = document.createElement('div');
    el.className = 'region-label';
    el.dataset.region = name;
    el.innerHTML =
      '<span class="rl-dot"></span><span class="rl-name"></span><span class="rl-val"></span>';
    el.addEventListener('click', (event) => {
      event.stopPropagation();
      callbacks.selectRegion(name);
    });
    labelsEl.appendChild(el);
    return el;
  }

  function regionStats(sites) {
    const stats = new Map();
    sites.forEach((site) => {
      const reg = normalizeRegion(site.region);
      if (!reg) return;
      if (!stats.has(reg)) stats.set(reg, { region: reg, sites: [] });
      stats.get(reg).sites.push(site);
    });
    stats.forEach((stat) => {
      stat.ph = mean(stat.sites.map((s) => s.ph));
      stat.health = mean(stat.sites.map((s) => s.health));
      stat.count = stat.sites.length;
      stat.lon = mean(stat.sites.map((s) => s.lon));
      stat.lat = mean(stat.sites.map((s) => s.lat));
    });
    return stats;
  }

  function ensureSelectedMarker() {
    if (selectedMarker) return;
    const group = new THREE.Group();

    const ring = new THREE.Mesh(
      new THREE.RingGeometry(0.17, 0.22, 48),
      new THREE.MeshBasicMaterial({
        color: 0xffffff,
        transparent: true,
        opacity: 0.8,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        side: THREE.DoubleSide
      })
    );
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.035;
    group.add(ring);

    const outer = new THREE.Mesh(
      new THREE.RingGeometry(0.3, 0.32, 48),
      new THREE.MeshBasicMaterial({
        color: 0x67e8f9,
        transparent: true,
        opacity: 0.35,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        side: THREE.DoubleSide
      })
    );
    outer.rotation.x = -Math.PI / 2;
    outer.position.y = 0.03;
    group.add(outer);

    const glow = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: glowTex,
        color: 0x9ff5ff,
        transparent: true,
        opacity: 0.6,
        blending: THREE.AdditiveBlending,
        depthWrite: false
      })
    );
    glow.scale.set(0.62, 0.62, 1);
    glow.position.y = 0.05;
    group.add(glow);

    const dot = new THREE.Mesh(
      new THREE.SphereGeometry(0.055, 12, 12),
      new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.95 })
    );
    dot.position.y = 0.1;
    group.add(dot);

    group.visible = false;
    worldGroup.add(group);
    selectedMarker = group;
    selectedRing = ring;
    selectedOuter = outer;
    selectedBase = glow;
    selectedLabel = document.createElement('div');
    selectedLabel.className = 'site-label';
    selectedLabel.style.display = 'none';
    labelsEl.appendChild(selectedLabel);
  }

  function updateRegionStyles(stats, selectedRegion) {
    regionInfo.forEach((info, name) => {
      const active = selectedRegion === name;
      const hasData = stats.has(name);
      const dim = selectedRegion && selectedRegion !== name;
      info.meshes.forEach((mesh) => {
        info.topMaterial.emissiveIntensity = active ? 1.25 : dim ? 0.25 : hasData ? 0.65 : 0.45;
        info.topMaterial.color.set(active ? '#0f6f88' : hasData ? '#0c5266' : '#083b4a');
        info.topMaterial.opacity = dim ? 0.9 : 0.95;
      });
      info.lineMaterials.forEach((mat) => {
        mat.opacity = active ? 0.9 : dim ? 0.16 : 0.4;
        mat.color.set(active ? 0xbff7ff : 0x6fe9ff);
      });
      info.active = active;
      info.dim = dim;
    });
  }

  function updateSitePoints(visibleSites) {
    const positions = [];
    const colors = [];
    const color = new THREE.Color();
    visibleSites.forEach((site) => {
      const x = projection.x(site.lon);
      const z = -projection.y(site.lat);
      const regionLift =
        hoveredRegionName && normalizeRegion(site.region) === hoveredRegionName
          ? REGION_HOVER_LIFT
          : 0;
      positions.push(x, terrainHeightAt(site.lon, site.lat) + 0.06 + regionLift, z);
      color.set(phColor(site.ph));
      colors.push(color.r, color.g, color.b);
    });
    if (sitePoints) {
      worldGroup.remove(sitePoints);
      sitePoints.geometry.dispose();
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
    geometry.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3));
    sitePoints = new THREE.Points(
      geometry,
      new THREE.PointsMaterial({
        size: 0.4,
        map: glowTex,
        vertexColors: true,
        transparent: true,
        opacity: 0.95,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        alphaTest: 0.01
      })
    );
    sitePoints.userData.isSites = true;
    worldGroup.add(sitePoints);
  }

  function updateHighlightSites() {
    if (highlightPoints) {
      worldGroup.remove(highlightPoints);
      highlightPoints.geometry.dispose();
      highlightPoints.material.dispose();
      highlightPoints = null;
    }
    const siteLookup = new Map(currentSites.map((s) => [s.site, s]));
    const positions = [];
    currentHighlightSites.forEach((siteId) => {
      const site = siteLookup.get(siteId);
      if (!site) return;
      const regionLift =
        hoveredRegionName && normalizeRegion(site.region) === hoveredRegionName
          ? REGION_HOVER_LIFT
          : 0;
      positions.push(
        projection.x(site.lon),
        terrainHeightAt(site.lon, site.lat) + 0.14 + regionLift,
        -projection.y(site.lat)
      );
    });
    if (sitePoints && sitePoints.material) {
      sitePoints.material.opacity = positions.length ? 0.48 : 0.95;
    }
    if (!positions.length) return;
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
    highlightPoints = new THREE.Points(
      geometry,
      new THREE.PointsMaterial({
        size: 0.68,
        map: glowTex,
        color: 0xc8f7ff,
        transparent: true,
        opacity: 0.9,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        alphaTest: 0.01
      })
    );
    highlightPoints.userData.isSites = true;
    worldGroup.add(highlightPoints);
  }

  function updateSelectedSite(site, sites) {
    const selected = site ? sites.find((s) => s.site === site) : null;
    if (!selected) {
      if (selectedMarker) selectedMarker.visible = false;
      if (selectedLabel) selectedLabel.style.display = 'none';
      return;
    }
    ensureSelectedMarker();
    const x = projection.x(selected.lon);
    const z = -projection.y(selected.lat);
    const regionLift =
      hoveredRegionName && normalizeRegion(selected.region) === hoveredRegionName
        ? REGION_HOVER_LIFT
        : 0;
    const y = terrainHeightAt(selected.lon, selected.lat) + regionLift;
    selectedMarker.position.set(x, y, z);
    const color = new THREE.Color(phColor(selected.ph));
    if (selectedRing) selectedRing.material.color.copy(color);
    if (selectedOuter) selectedOuter.material.color.copy(color);
    if (selectedBase) selectedBase.material.color.copy(color);
    selectedMarker.visible = true;
    selectedLabel.style.display = 'block';
    selectedLabel.innerHTML =
      '<span class="rl-dot" style="background:' + phColor(selected.ph) + '"></span>' +
      '<span class="rl-name">' + selected.site + ' · ' + selected.region + '</span>' +
      '<span class="rl-val">pH ' + (selected.ph == null ? '--' : Number(selected.ph).toFixed(2)) + '</span>';
  }

  function ensurePhotoBoard() {
    if (photoBoard) return photoBoard;
    const group = new THREE.Group();
    const backing = new THREE.Mesh(
      new THREE.PlaneGeometry(1.22, 0.94),
      new THREE.MeshBasicMaterial({
        color: 0x031822,
        transparent: true,
        opacity: 0.92,
        side: THREE.DoubleSide
      })
    );
    group.add(backing);
    photoBoardPhotoMaterial = new THREE.MeshBasicMaterial({
      color: 0x052b38,
      side: THREE.DoubleSide,
      toneMapped: false
    });
    const photo = new THREE.Mesh(new THREE.PlaneGeometry(1.1, 0.84), photoBoardPhotoMaterial);
    photo.position.z = 0.012;
    group.add(photo);
    const frame = new THREE.LineSegments(
      new THREE.EdgesGeometry(new THREE.PlaneGeometry(1.25, 0.97)),
      new THREE.LineBasicMaterial({ color: 0x67e8f9, transparent: true, opacity: 0.92 })
    );
    frame.position.z = 0.022;
    group.add(frame);
    const stem = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(0, -0.66, 0),
        new THREE.Vector3(0, -0.46, 0)
      ]),
      new THREE.LineBasicMaterial({ color: 0x67e8f9, transparent: true, opacity: 0.65 })
    );
    group.add(stem);
    group.scale.setScalar(PHOTO_BOARD_SCALE);
    group.visible = false;
    worldGroup.add(group);
    photoBoard = group;
    return group;
  }

  function clearPhotoBoard() {
    photoBoardToken += 1;
    if (photoBoardTexture) {
      photoBoardTexture.dispose();
      photoBoardTexture = null;
    }
    if (photoBoardPhotoMaterial) {
      photoBoardPhotoMaterial.map = null;
      photoBoardPhotoMaterial.color.set(0x052b38);
      photoBoardPhotoMaterial.needsUpdate = true;
    }
    if (photoBoard) photoBoard.visible = false;
    photoBoardSite = null;
    photoBoardUrl = null;
    photoBoardRegion = null;
    if (selectedLabel && currentSelectedSite) selectedLabel.style.display = 'block';
  }

  function updatePhotoBoard(selectedSite, photos) {
    const list = selectedSite && photos ? photos[selectedSite] : null;
    if (!list || !list.length) {
      clearPhotoBoard();
      return;
    }
    const selected = currentSites.find((s) => s.site === selectedSite);
    if (!selected) {
      clearPhotoBoard();
      return;
    }
    ensurePhotoBoard();
    const url = list[0];
    const siteChanged = photoBoardSite !== selectedSite;
    const urlChanged = photoBoardUrl !== url;
    photoBoardBaseY =
      terrainHeightAt(selected.lon, selected.lat) + 0.66 * PHOTO_BOARD_SCALE;
    photoBoardRegion = normalizeRegion(selected.region);
    photoBoard.position.set(
      projection.x(selected.lon),
      photoBoardBaseY,
      -projection.y(selected.lat)
    );
    photoBoard.visible = true;
    if (siteChanged || urlChanged) {
      photoBoardSite = selectedSite;
      photoBoardUrl = url;
      photoBoardToken += 1;
      const token = photoBoardToken;
      if (photoBoardTexture) {
        photoBoardTexture.dispose();
        photoBoardTexture = null;
      }
      if (photoBoardPhotoMaterial) {
        photoBoardPhotoMaterial.map = null;
        photoBoardPhotoMaterial.color.set(0x052b38);
        photoBoardPhotoMaterial.needsUpdate = true;
      }
      new THREE.TextureLoader().load(
        url,
        (tex) => {
          if (token !== photoBoardToken) {
            tex.dispose();
            return;
          }
          tex.colorSpace = THREE.SRGBColorSpace;
          tex.anisotropy = renderer.capabilities.getMaxAnisotropy();
          photoBoardTexture = tex;
          photoBoardPhotoMaterial.map = tex;
      photoBoardPhotoMaterial.color.set(PHOTO_BOARD_BRIGHTNESS);
          photoBoardPhotoMaterial.needsUpdate = true;
        },
        undefined,
        () => {
          if (token === photoBoardToken) clearPhotoBoard();
        }
      );
    }
  }

  function updateRegionLabels(stats, selectedRegion) {
    stats.forEach((stat, region) => {
      if (!regionLabels.has(region)) regionLabels.set(region, makeRegionLabel(region));
      const el = regionLabels.get(region);
      const active = selectedRegion === region;
      el.classList.toggle('active', active);
      el.classList.toggle('dim', Boolean(selectedRegion) && !active);
      el.querySelector('.rl-dot').style.background = phColor(stat.ph);
      el.querySelector('.rl-name').textContent = region;
      el.querySelector('.rl-val').textContent = 'pH ' + (stat.ph == null ? '--' : stat.ph.toFixed(2));
    });
    regionLabels.forEach((el, region) => {
      if (!stats.has(region)) {
        el.style.display = 'none';
      } else {
        el.style.display = '';
      }
    });
  }

  function updateScreenSites() {
    const w = labelsEl.clientWidth;
    const h = labelsEl.clientHeight;
    const v = new THREE.Vector3();
    screenSites = currentVisibleSites.map((site) => {
      const x = projection.x(site.lon);
      const z = -projection.y(site.lat);
      const regionLift =
        hoveredRegionName && normalizeRegion(site.region) === hoveredRegionName
          ? REGION_HOVER_LIFT
          : 0;
      v.set(x, terrainHeightAt(site.lon, site.lat) + 0.06 + regionLift, z).project(camera);
      return {
        site,
        sx: (v.x * 0.5 + 0.5) * w,
        sy: (-v.y * 0.5 + 0.5) * h,
        visible: v.z > -1 && v.z < 1
      };
    });
  }

  function photoBoardScreenRect(w, h) {
    if (!photoBoard || !photoBoard.visible) return null;
    photoBoard.updateMatrixWorld();
    const corners = [
      [-0.68, -0.55, 0],
      [0.68, -0.55, 0],
      [0.68, 0.55, 0],
      [-0.68, 0.55, 0]
    ];
    let left = Infinity;
    let right = -Infinity;
    let top = Infinity;
    let bottom = -Infinity;
    corners.forEach((corner) => {
      const p = new THREE.Vector3(corner[0], corner[1], corner[2])
        .applyMatrix4(photoBoard.matrixWorld)
        .project(camera);
      const px = (p.x * 0.5 + 0.5) * w;
      const py = (-p.y * 0.5 + 0.5) * h;
      left = Math.min(left, px);
      right = Math.max(right, px);
      top = Math.min(top, py);
      bottom = Math.max(bottom, py);
    });
    return { left, right, top, bottom };
  }

  function updateOverlay() {
    const w = labelsEl.clientWidth;
    const h = labelsEl.clientHeight;
    const v = new THREE.Vector3();
    const stats = regionStats(currentSites);
    const boardRect = photoBoardScreenRect(w, h);
    const selectedSiteObj = currentSelectedSite
      ? currentSites.find((s) => s.site === currentSelectedSite)
      : null;

    regionLabels.forEach((el, region) => {
      const stat = stats.get(region);
      if (!stat) return;
      if (selectedSiteObj && selectedSiteObj.region === region) {
        el.style.display = 'none';
        return;
      }
      const x = projection.x(stat.lon);
      const z = -projection.y(stat.lat);
      const regionLift = region === hoveredRegionName ? REGION_HOVER_LIFT : 0;
      v.set(x, terrainHeightAt(stat.lon, stat.lat) + 0.48 + regionLift, z).project(camera);
      const px = (v.x * 0.5 + 0.5) * w;
      const py = (-v.y * 0.5 + 0.5) * h;
      if (
        boardRect &&
        px > boardRect.left - 18 &&
        px < boardRect.right + 18 &&
        py > boardRect.top - 18 &&
        py < boardRect.bottom + 18
      ) {
        el.style.display = 'none';
        return;
      }
      el.style.display = '';
      el.style.left = px.toFixed(1) + 'px';
      el.style.top = py.toFixed(1) + 'px';
    });

    if (currentSelectedSite) {
      const selected = currentSites.find((s) => s.site === currentSelectedSite);
      if (selected && selectedLabel) {
        const x = projection.x(selected.lon);
        const z = -projection.y(selected.lat);
        const regionLift =
          hoveredRegionName && normalizeRegion(selected.region) === hoveredRegionName
            ? REGION_HOVER_LIFT
            : 0;
        const labelY =
          photoBoard && photoBoard.visible
            ? photoBoardBaseY + regionLift + 0.53 * PHOTO_BOARD_SCALE
            : terrainHeightAt(selected.lon, selected.lat) + 0.48 + regionLift;
        v.set(x, labelY, z).project(camera);
        selectedLabel.style.left = ((v.x * 0.5 + 0.5) * w).toFixed(1) + 'px';
        selectedLabel.style.top = ((-v.y * 0.5 + 0.5) * h).toFixed(1) + 'px';
      }
    }

    if (hoveredSite) {
      const found = screenSites.find((s) => s.site === hoveredSite.site);
      if (found) {
        hoverRing.style.display = 'block';
        hoverRing.style.left = found.sx + 'px';
        hoverRing.style.top = found.sy + 'px';
      }
    } else {
      hoverRing.style.display = 'none';
    }
  }

  function showTip(site, sx, sy) {
    if (!tipEl) return;
    tipEl.innerHTML =
      '<div class="tip-title">' + site.site + ' <span>' + site.region + '</span></div>' +
      '<div class="tip-row"><b>pH</b><span>' + (site.ph == null ? '--' : Number(site.ph).toFixed(2)) + '</span></div>' +
      '<div class="tip-row"><b>铝饱和度</b><span>' + (site.al == null ? '--' : Number(site.al).toFixed(1) + '%') + '</span></div>' +
      '<div class="tip-row"><b>健康评分</b><span>' + (site.health == null ? '--' : Number(site.health).toFixed(1)) + '</span></div>' +
      '<div class="tip-row"><b>采样</b><span>' + (site.latest || '-') + '</span></div>';
    tipEl.style.display = 'block';
    tipEl.style.left = sx + 'px';
    tipEl.style.top = sy + 'px';
  }

  function hideTip() {
    if (tipEl) tipEl.style.display = 'none';
  }

  function findSiteAt(clientX, clientY) {
    const rect = labelsEl.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const mx = (clientX - rect.left) * (labelsEl.clientWidth / rect.width);
    const my = (clientY - rect.top) * (labelsEl.clientHeight / rect.height);
    let best = null;
    let bestD = 17 * 17;
    screenSites.forEach((entry) => {
      if (!entry.visible) return;
      const dx = entry.sx - mx;
      const dy = entry.sy - my;
      const d = dx * dx + dy * dy;
      if (d < bestD) {
        bestD = d;
        best = entry;
      }
    });
    return best;
  }

  function regionAtPointer(clientX, clientY) {
    if (!terrainMesh || !demRegionIds) return -1;
    const rect = labelsEl.getBoundingClientRect();
    if (!rect.width || !rect.height) return -1;
    const nx = (clientX - rect.left) / rect.width;
    const ny = (clientY - rect.top) / rect.height;
    pointerNdc.set(nx * 2 - 1, -(ny * 2 - 1));
    raycaster.setFromCamera(pointerNdc, camera);
    const hits = raycaster.intersectObject(terrainMesh, false);
    for (let i = 0; i < hits.length; i++) {
      const uv = hits[i].uv;
      if (!uv) continue;
      const i0 = Math.max(0, Math.min(demCols - 1, Math.round(uv.x * (demCols - 1))));
      const j0 = Math.max(0, Math.min(demRows - 1, Math.round(uv.y * (demRows - 1))));
      const rid = demRegionIds[j0 * demCols + i0];
      if (rid >= 0 && rid < regionNames.length) return rid;
    }
    return -1;
  }

  let pointerDown = null;
  container.addEventListener('pointerdown', (e) => {
    cameraFly = null;
    pointerDown = { x: e.clientX, y: e.clientY };
  });
  container.addEventListener('pointermove', (e) => {
    if (e.target && e.target.closest && e.target.closest('.region-label, .site-label')) {
      hideTip();
      hoveredSite = null;
      return;
    }
    const hit = findSiteAt(e.clientX, e.clientY);
    maybeHover(hit ? hit.site : null, hit);
    const now = performance.now();
    if (now - lastRegionHoverCheck > 35) {
      lastRegionHoverCheck = now;
      setHoveredRegion(regionAtPointer(e.clientX, e.clientY));
    }
  });
  container.addEventListener('pointerleave', () => {
    hideTip();
    hoveredSite = null;
    hoverPaused = false;
    setHoveredRegion(-1);
  });
  container.addEventListener('pointerenter', () => {
    hoverPaused = true;
  });
  container.addEventListener('click', (e) => {
    if (e.target && e.target.closest && e.target.closest('.region-label, .site-label')) return;
    if (pointerDown && Math.hypot(e.clientX - pointerDown.x, e.clientY - pointerDown.y) > 5) return;
    const hit = findSiteAt(e.clientX, e.clientY);
    if (hit) callbacks.selectSite(hit.site.site);
  });

  function maybeHover(site, hit) {
    hoveredSite = site || null;
    if (site) {
      showTip(site, hit.sx, hit.sy);
      container.style.cursor = 'pointer';
    } else {
      hideTip();
      container.style.cursor = 'grab';
    }
  }

  function update(data) {
    currentSites = data.sites || [];
    currentVisibleSites = data.visibleSites || currentSites;
    currentSelectedSite = data.selectedSite || null;
    currentSelectedRegion = data.selectedRegion || null;
    currentHighlightSites = data.highlightSites || [];
    const stats = regionStats(currentSites);

    updateRegionStyles(stats, currentSelectedRegion);
    updateRegionLabels(stats, currentSelectedRegion);
    updateSitePoints(currentVisibleSites);
    updateHighlightSites();
    updateSelectedSite(currentSelectedSite, currentSites);
    updatePhotoBoard(currentSelectedSite, data.photos || {});
  }

  function easeInOutCubic(t) {
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  }

  function cameraDirection() {
    const dir = camera.position.clone().sub(controls.target);
    if (dir.lengthSq() < 1e-6) dir.set(0, 0.5, 1);
    if (dir.y < 0.35) dir.y = 0.35;
    return dir.normalize();
  }

  function startCameraFly(toPosition, toTarget, duration) {
    cameraFly = {
      fromPosition: camera.position.clone(),
      fromTarget: controls.target.clone(),
      toPosition: toPosition.clone(),
      toTarget: toTarget.clone(),
      start: performance.now(),
      duration: duration || 1150
    };
  }

  function focusSite(siteId) {
    const selected = currentSites.find((s) => s.site === siteId);
    if (!selected) return false;
    const x = projection.x(selected.lon);
    const z = -projection.y(selected.lat);
    const y = terrainHeightAt(selected.lon, selected.lat);
    const targetY = photoBoard && photoBoard.visible ? photoBoardBaseY : y + 0.2;
    const target = new THREE.Vector3(x, targetY, z);
    startCameraFly(target.clone().add(cameraDirection().multiplyScalar(8.6)), target, 1150);
    return true;
  }

  function focusRegion(region) {
    const matches = currentSites.filter((s) => s.region === region);
    if (!matches.length) return false;
    let x = 0;
    let y = 0;
    let z = 0;
    matches.forEach((s) => {
      x += projection.x(s.lon);
      z += -projection.y(s.lat);
      y += terrainHeightAt(s.lon, s.lat);
    });
    x /= matches.length;
    y /= matches.length;
    z /= matches.length;
    const target = new THREE.Vector3(x, y + 0.35, z);
    startCameraFly(target.clone().add(cameraDirection().multiplyScalar(11.2)), target, 1250);
    return true;
  }

  function focusSites(siteIds) {
    const ids = siteIds || [];
    const matches = currentSites.filter((s) => ids.indexOf(s.site) >= 0);
    if (!matches.length) return false;
    if (matches.length === 1) return focusSite(matches[0].site);
    let x = 0;
    let y = 0;
    let z = 0;
    matches.forEach((s) => {
      x += projection.x(s.lon);
      z += -projection.y(s.lat);
      y += terrainHeightAt(s.lon, s.lat);
    });
    x /= matches.length;
    y /= matches.length;
    z /= matches.length;
    let maxDist = 0;
    matches.forEach((s) => {
      const dx = projection.x(s.lon) - x;
      const dz = -projection.y(s.lat) - z;
      maxDist = Math.max(maxDist, Math.hypot(dx, dz));
    });
    const target = new THREE.Vector3(x, y + 0.35, z);
    const distance = Math.max(9.0, Math.min(17.0, 7.2 + maxDist * 2.4));
    startCameraFly(target.clone().add(cameraDirection().multiplyScalar(distance)), target, 1250);
    return true;
  }

  function resetView(duration) {
    startCameraFly(DEFAULT_CAMERA_POS.clone(), DEFAULT_CAMERA_TARGET.clone(), duration || 1200);
  }

  function setZoom(zoom) {
    const value = Number(zoom);
    camera.zoom = Number.isFinite(value) ? Math.max(0.2, Math.min(2, value)) : 1;
    camera.updateProjectionMatrix();
  }

  function applyViewOffset() {
    const w = container.clientWidth;
    const h = container.clientHeight;
    if (!w || !h) return;
    if (viewOffsetX || viewOffsetY) {
      camera.setViewOffset(w, h, viewOffsetX * w, viewOffsetY * h, w, h);
    } else {
      camera.clearViewOffset();
    }
  }

  function setPan(x, y) {
    viewOffsetX = Number(x) || 0;
    viewOffsetY = Number(y) || 0;
    applyViewOffset();
  }

  function resize() {
    const w = container.clientWidth;
    const h = container.clientHeight;
    if (!w || !h) return;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2.0));
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    applyViewOffset();
    camera.updateProjectionMatrix();
    if (composer) composer.setSize(w, h);
  }

  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  const bloomPass = new UnrealBloomPass(new THREE.Vector2(1024, 768), 0.38, 0.55, 0.22);
  composer.addPass(bloomPass);
  composer.addPass(new OutputPass());

  if (window.ResizeObserver) {
    const ro = new ResizeObserver(resize);
    ro.observe(container);
  }
  window.addEventListener('resize', resize);
  resize();

  const clock = new THREE.Clock();
  let frameId = 0;
  function animate() {
    frameId = requestAnimationFrame(animate);
    const delta = Math.min(clock.getDelta(), 0.1);
    const t = clock.elapsedTime;
    waterUniforms.uTime.value = t;
    waterUniforms.uCameraPos.value.copy(camera.position);
    if (cameraFly) {
      const progress = Math.min(1, (performance.now() - cameraFly.start) / cameraFly.duration);
      const eased = easeInOutCubic(progress);
      camera.position.lerpVectors(cameraFly.fromPosition, cameraFly.toPosition, eased);
      controls.target.lerpVectors(cameraFly.fromTarget, cameraFly.toTarget, eased);
      if (progress >= 1) cameraFly = null;
    }
    controls.autoRotate = autoRotateEnabled && !hoverPaused && !cameraFly;
    controls.autoRotateSpeed = rotateSpeed;
    controls.update(delta);
    platform.rotation.y = t * 0.035;
    stars.rotation.y = t * 0.006;

    if (selectedMarker && selectedMarker.visible) {
      const pulse = 0.5 + 0.5 * Math.sin(t * 2.4);
      if (selectedRing) {
        selectedRing.scale.setScalar(1 + pulse * 0.18);
        selectedRing.material.opacity = 0.55 + pulse * 0.35;
      }
      if (selectedOuter) selectedOuter.scale.setScalar(1 + pulse * 0.08);
    }

    if (photoBoard && photoBoard.visible) {
      const lift =
        hoveredRegionName && photoBoardRegion === hoveredRegionName ? REGION_HOVER_LIFT : 0;
      photoBoard.position.y = photoBoardBaseY + lift;
      photoBoard.rotation.y = Math.atan2(
        camera.position.x - photoBoard.position.x,
        camera.position.z - photoBoard.position.z
      );
    }

    if (highlightPoints) {
      const pulse = 0.5 + 0.5 * Math.sin(t * 3.2);
      highlightPoints.material.opacity = 0.72 + 0.23 * pulse;
      highlightPoints.material.size = 0.62 + 0.1 * pulse;
    }

    updateScreenSites();
    updateOverlay();
    composer.render();
  }

  animate();

  return {
    update,
    resize,
    focusSite,
    focusRegion,
    focusSites,
    resetView,
    setZoom,
    setPan,
    setRotateSpeed: function (value) {
      const v = Number(value);
      rotateSpeed = Number.isFinite(v) ? Math.max(0, Math.min(3, v)) : 0.34;
      controls.autoRotateSpeed = rotateSpeed;
    },
    setAutoRotate: function (enabled) {
      autoRotateEnabled = Boolean(enabled);
    },
    dispose: function () {
      cancelAnimationFrame(frameId);
      window.removeEventListener('resize', resize);
      controls.dispose();
      renderer.dispose();
    }
  };
}

window.SoilMap3D = { create: createSoilMap };
