/**
 * vue-bits Galaxy（WebGL2 着色器版）：星空前飞、闪烁、斥力、点击跃迁。
 * 无 WebGL2 时回退到 Canvas 2D。
 */
export function mountGalaxy(opts = {}) {
  if (document.querySelector('canvas.galaxy-bg')) return () => {};
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const canvas = document.createElement('canvas');
  canvas.className = 'galaxy-bg';
  canvas.setAttribute('aria-hidden', 'true');
  Object.assign(canvas.style, {
    position: 'fixed', inset: '0', width: '100%', height: '100%',
    zIndex: '0', pointerEvents: 'none',
  });
  document.body.prepend(canvas);

  const gl = canvas.getContext('webgl2', {
    alpha: false, antialias: false, depth: false, stencil: false, premultipliedAlpha: false,
  });
  if (!gl) return mountGalaxy2d(canvas, opts, reduced);
  return mountGalaxyGl(canvas, gl, opts, reduced);
}

function mountGalaxyGl(canvas, gl, opts, reduced) {
  const MAX_LAYERS = 8;
  const MAX_COLORS = 4;
  const palette = (opts.starColors || ['#eef5ff', '#9ef2d0', '#7eb8ff', '#c9b8ff']).slice(0, MAX_COLORS);
  const density = Math.max(0.01, opts.density ?? 1.1);
  const starSpeed = opts.starSpeed ?? 0.55;
  const speed = opts.speed ?? 1;
  const glow = Math.max(0, opts.glowIntensity ?? 0.42);
  const twinkle = Math.min(1, Math.max(0, opts.twinkleIntensity ?? 0.35));
  const layers = Math.min(MAX_LAYERS, Math.max(2, Math.round(opts.layers ?? 5)));
  const repulsion = opts.repulsionStrength ?? 2.4;
  const mouseOn = opts.mouseInteraction !== false;
  const mouseRepulsion = opts.mouseRepulsion !== false;
  const clickWarp = opts.clickWarp !== false;
  const rotationSpeed = opts.rotationSpeed ?? 0.12;
  const flare = opts.flareIntensity ?? 1.1;
  const starSize = opts.starSize ?? 1.05;
  const introOn = opts.intro !== false && !reduced;

  const VERTEX = `#version 300 es
in vec2 aPosition;
void main(){ gl_Position = vec4(aPosition,0.0,1.0); }`;

  const FRAGMENT = `#version 300 es
precision highp float;
precision highp int;
uniform float uTime;
uniform vec2 uResolution;
uniform vec2 uFocal;
uniform vec2 uRotation;
uniform float uGloss;
uniform float uDepth;
uniform float uDensity;
uniform float uHueShift;
uniform float uSpeed;
uniform vec2 uMouse;
uniform float uStarGlow;
uniform float uFlareGain;
uniform float uSquash;
uniform float uSaturation;
uniform float uMouseRepulsion;
uniform float uTwinkleIntensity;
uniform float uRotationAngle;
uniform float uRepulsionStrength;
uniform float uMouseActiveFactor;
uniform float uAutoCenterRepulsion;
uniform int uLayers;
uniform vec3 uColors[${MAX_COLORS}];
uniform int uColorCount;
uniform float uWarp;
uniform float uReveal;
uniform float uMode;
uniform vec3 uBackground;
uniform float uOpacity;
out vec4 outColor;
#define STAR_COLOR_CUTOFF 0.2
#define MAT45 mat2(0.7071, -0.7071, 0.7071, 0.7071)
#define PERIOD 3.0
#define PALETTE
#define REPEL
#define WARP
float Hash21(vec2 p){ p=fract(p*vec2(123.34,456.21)); p+=dot(p,p+45.32); return fract(p.x*p.y); }
float tri(float x){ return abs(fract(x)*2.0-1.0); }
float tris(float x){ float t=fract(x); return 1.0-smoothstep(0.0,1.0,abs(2.0*t-1.0)); }
float trisn(float x){ float t=fract(x); return 2.0*(1.0-smoothstep(0.0,1.0,abs(2.0*t-1.0)))-1.0; }
vec3 hsv2rgb(vec3 c){ vec4 K=vec4(1.0,2.0/3.0,1.0/3.0,3.0); vec3 p=abs(fract(c.xxx+K.xyz)*6.0-K.www); return c.z*mix(K.xxx,clamp(p-K.xxx,0.0,1.0),c.y); }
float Star(vec2 uv, float flare, vec2 radial, float invReach){
  float along=dot(uv,radial);
  float d=sqrt(max(dot(uv,uv)-uSquash*along*along,0.0));
  float m=uStarGlow/d;
  float rays=smoothstep(0.0,1.0,1.0-abs(uv.x*uv.y*1000.0));
  m+=rays*flare*uFlareGain;
  uv*=MAT45;
  rays=smoothstep(0.0,1.0,1.0-abs(uv.x*uv.y*1000.0));
  m+=rays*0.3*flare*uFlareGain;
  m*=smoothstep(1.0,0.2,d*invReach);
  m*=mix(1.0,smoothstep(1.0,0.55,length(uv)*invReach),min(uWarp*4.0,1.0));
  return m;
}
vec3 StarLayer(vec2 uv, vec2 radial, vec2 repelAt, float pushCells, float spread){
  vec3 col=vec3(0.0);
  vec2 gv=fract(uv)-0.5;
  vec2 id=floor(uv);
  for(int y=-1;y<=1;y++){
    for(int x=-1;x<=1;x++){
      vec2 offset=vec2(float(x),float(y));
      vec2 si=id+offset;
      float seed=Hash21(si);
      float size=fract(seed*345.32);
      float glossLocal=tri(uGloss/(PERIOD*seed+1.0));
      float flareSize=smoothstep(0.9,1.0,size)*glossLocal;
      float pick=Hash21(si+7.0)*float(uColorCount);
      vec3 base=uColors[int(min(floor(pick),float(uColorCount-1)))];
      vec2 pad=vec2(tris(seed*34.0+uTime*uSpeed/10.0),tris(seed*38.0+uTime*uSpeed/30.0))-0.5;
      vec2 away=si+0.5+pad-repelAt;
      float dist=length(away);
      float q=dist*spread;
      float cells=pushCells*exp(-q*q);
      float moved=cells*inversesqrt(1.0+cells*cells*2.78);
      vec2 shift=away*(moved/max(dist,0.0001));
      float invReach=1.0/(1.0-moved);
      float star=Star(gv-offset-pad-shift,flareSize,radial,invReach);
      float tw=trisn(uTime*uSpeed+seed*6.2831)*0.5+1.0;
      tw=mix(1.0,tw,uTwinkleIntensity);
      col+=star*tw*size*base;
    }
  }
  return col;
}
void main(){
  vec2 focalPx=uFocal*uResolution;
  vec2 uv=(gl_FragCoord.xy-focalPx)/uResolution.y;
  vec2 repelAt=vec2(0.0);
  float strength=0.0;
  float push=0.0;
  if(uAutoCenterRepulsion>0.0){ strength=uAutoCenterRepulsion; push=strength*0.05; }
  else if(uMouseRepulsion>0.5){ repelAt=(uMouse*uResolution-focalPx)/uResolution.y; strength=max(uRepulsionStrength,0.0); push=strength*0.05*uMouseActiveFactor; }
  else { uv+=(uMouse-vec2(0.5))*0.1*uMouseActiveFactor; }
  float radius=0.16+0.04*strength;
  vec2 radial=length(uv)>0.0001?normalize(uv):vec2(1.0,0.0);
  float angle=uRotationAngle;
  mat2 R=mat2(cos(angle),-sin(angle),sin(angle),cos(angle));
  mat2 F=mat2(uRotation.x,-uRotation.y,uRotation.y,uRotation.x);
  uv=F*(R*uv); radial=F*(R*radial); repelAt=F*(R*repelAt);
  vec3 col=vec3(0.0);
  float L=float(uLayers);
  for(int k=0;k<${MAX_LAYERS};k++){
    if(k>=uLayers) break;
    float i=float(k)/L;
    float depth=fract(i+uDepth);
    float scale=mix(20.0*uDensity,0.5*uDensity,depth);
    float fade=depth*smoothstep(1.0,0.9,depth);
    vec2 offset=vec2(i*453.32);
    col+=StarLayer(uv*scale+offset,radial,repelAt*scale+offset,push*scale,1.0/(scale*radius))*fade;
  }
  col*=uReveal;
  float alpha=min(smoothstep(0.0,0.3,length(col)),1.0)*uOpacity;
  outColor=vec4(mix(uBackground,col,uOpacity),1.0);
}`;

  function compile(type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      console.warn('[galaxy]', gl.getShaderInfoLog(sh));
      gl.deleteShader(sh);
      return null;
    }
    return sh;
  }

  const vs = compile(gl.VERTEX_SHADER, VERTEX);
  const fs = compile(gl.FRAGMENT_SHADER, FRAGMENT);
  if (!vs || !fs) return mountGalaxy2d(canvas, opts, reduced);
  const program = gl.createProgram();
  gl.attachShader(program, vs);
  gl.attachShader(program, fs);
  gl.bindAttribLocation(program, 0, 'aPosition');
  gl.linkProgram(program);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    console.warn('[galaxy]', gl.getProgramInfoLog(program));
    return mountGalaxy2d(canvas, opts, reduced);
  }

  const uniforms = {};
  const n = gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS);
  for (let i = 0; i < n; i += 1) {
    const info = gl.getActiveUniform(program, i);
    if (info) uniforms[info.name.replace('[0]', '')] = gl.getUniformLocation(program, info.name);
  }

  const buf = gl.createBuffer();
  const vao = gl.createVertexArray();
  gl.bindVertexArray(vao);
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

  const probe = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  function parseColor(hex) {
    probe.clearRect(0, 0, 1, 1);
    probe.fillStyle = '#000';
    probe.fillStyle = hex;
    probe.fillRect(0, 0, 1, 1);
    const [r, g, b] = probe.getImageData(0, 0, 1, 1).data;
    return [r / 255, g / 255, b / 255];
  }
  const colors = new Float32Array(MAX_COLORS * 3);
  palette.forEach((c, i) => colors.set(parseColor(c), i * 3));

  const st = {
    time: 0, gloss: 0, depth: 0, angle: 0,
    mx: 0.5, my: 0.5, active: 0, boost: 0,
    reveal: introOn ? 0 : 1,
  };
  let raf = 0;
  let last = 0;
  let alive = true;
  let dpr = 1;

  function resize() {
    dpr = Math.min(2, devicePixelRatio || 1);
    canvas.width = Math.floor(innerWidth * dpr);
    canvas.height = Math.floor(innerHeight * dpr);
  }

  function onMove(e) {
    if (!mouseOn) return;
    st.mx = e.clientX / Math.max(1, innerWidth);
    st.my = 1 - e.clientY / Math.max(1, innerHeight);
    st.active = Math.min(1, st.active + 0.2);
  }
  function onClick(e) {
    if (!clickWarp || reduced) return;
    if (e.target.closest('button,a,input,select,textarea,.card,.sm-scope,.modal,.login-card,.topbar,.vb-carousel')) return;
    st.boost = Math.min(1, st.boost + 0.9);
  }

  function frame(now) {
    if (!alive) return;
    raf = requestAnimationFrame(frame);
    if (document.hidden) return;
    const dt = last ? Math.min(0.05, Math.max(0.0005, (now - last) / 1000)) : 1 / 60;
    last = now;
    const motion = reduced ? 0 : 1;
    st.time += dt * speed * motion;
    st.gloss = (st.gloss + dt * starSpeed * (1 + st.boost * 4) * motion) % 1;
    st.depth = (st.depth + dt * starSpeed * 0.35 * (1 + st.boost * 3) * motion) % 1;
    st.angle += dt * rotationSpeed * motion;
    if (st.boost > 0) st.boost = Math.max(0, st.boost - dt * 0.65);
    if (st.active > 0) st.active = Math.max(0, st.active - dt * 0.35);
    if (st.reveal < 1) st.reveal = Math.min(1, st.reveal + dt / 2.2);

    const stretch = 1 + st.boost * 5;
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.useProgram(program);
    gl.bindVertexArray(vao);
    gl.uniform1f(uniforms.uTime, st.time);
    gl.uniform2f(uniforms.uResolution, canvas.width, canvas.height);
    gl.uniform2f(uniforms.uFocal, 0.5, 0.5);
    gl.uniform2f(uniforms.uRotation, 1, 0);
    gl.uniform1f(uniforms.uGloss, st.gloss);
    gl.uniform1f(uniforms.uDepth, st.depth);
    gl.uniform1f(uniforms.uDensity, density);
    gl.uniform1f(uniforms.uHueShift, opts.hueShift ?? 150);
    gl.uniform1f(uniforms.uSpeed, speed);
    gl.uniform2f(uniforms.uMouse, st.mx, st.my);
    gl.uniform1f(uniforms.uStarGlow, (0.05 * glow * starSize) / Math.pow(stretch, 0.6));
    gl.uniform1f(uniforms.uFlareGain, glow * flare);
    gl.uniform1f(uniforms.uSquash, 1 - 1 / (stretch * stretch));
    gl.uniform1f(uniforms.uSaturation, opts.saturation ?? 0.15);
    gl.uniform1f(uniforms.uMouseRepulsion, mouseRepulsion ? 1 : 0);
    gl.uniform1f(uniforms.uTwinkleIntensity, twinkle);
    gl.uniform1f(uniforms.uRotationAngle, st.angle);
    gl.uniform1f(uniforms.uRepulsionStrength, repulsion);
    gl.uniform1f(uniforms.uMouseActiveFactor, st.active);
    gl.uniform1f(uniforms.uAutoCenterRepulsion, 0);
    gl.uniform1i(uniforms.uLayers, layers);
    gl.uniform3fv(uniforms.uColors, colors);
    gl.uniform1i(uniforms.uColorCount, palette.length);
    gl.uniform1f(uniforms.uWarp, st.boost);
    const fade = Math.min(1, st.reveal / 0.35);
    gl.uniform1f(uniforms.uReveal, fade * fade * (3 - 2 * fade));
    gl.uniform1f(uniforms.uMode, 0);
    gl.uniform3f(uniforms.uBackground, 0.02, 0.027, 0.05);
    gl.uniform1f(uniforms.uOpacity, 1);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  resize();
  window.addEventListener('resize', resize);
  window.addEventListener('pointermove', onMove, { passive: true });
  window.addEventListener('click', onClick);
  raf = requestAnimationFrame(frame);

  return () => {
    alive = false;
    cancelAnimationFrame(raf);
    window.removeEventListener('resize', resize);
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('click', onClick);
    canvas.remove();
  };
}

/** Canvas 2D 回退 */
function mountGalaxy2d(canvas, opts, reduced) {
  const ctx = canvas.getContext('2d', { alpha: false });
  const density = opts.density ?? 1;
  const starSpeed = opts.starSpeed ?? 0.55;
  const speed = opts.speed ?? 1;
  const glow = opts.glowIntensity ?? 0.45;
  const twinkle = opts.twinkleIntensity ?? 0.35;
  const layers = Math.max(2, Math.min(6, opts.layers ?? 4));
  const repulsion = opts.repulsionStrength ?? 2.2;
  const palette = opts.starColors || ['#e8f2ff', '#9ef2d0', '#7eb8ff', '#c9b8ff'];
  let w = 0; let h = 0; let cx = 0; let cy = 0;
  let mx = 0.5; let my = 0.5; let warp = 0; let intro = 1.4;
  let alive = true; let raf = 0; let last = performance.now();
  const stars = [];

  function resize() {
    const dpr = Math.min(2, devicePixelRatio || 1);
    w = innerWidth; h = innerHeight;
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    cx = w * 0.5; cy = h * 0.48;
    stars.length = 0;
    const count = Math.floor((300 + w * h * 0.00025) * density);
    for (let i = 0; i < count; i += 1) stars.push(makeStar(Math.random()));
  }
  function makeStar(z) {
    return {
      x: (Math.random() - 0.5) * 2.4, y: (Math.random() - 0.5) * 2.4, z: z ?? Math.random(),
      layer: 1 + Math.floor(Math.random() * layers),
      size: 0.4 + Math.random() * 1.6, phase: Math.random() * Math.PI * 2,
      color: palette[Math.floor(Math.random() * palette.length)], flare: Math.random() > 0.9,
    };
  }
  function hexA(hex, a) {
    const h = hex.replace('#', '');
    const full = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
    const n = parseInt(full, 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${Math.max(0, Math.min(1, a))})`;
  }
  function tick(now) {
    if (!alive) return;
    const dt = Math.min(0.05, (now - last) / 1000); last = now;
    if (intro > 0) intro = Math.max(0, intro - dt);
    if (warp > 0) warp = Math.max(0, warp - dt * 0.7);
    const boost = 1 + warp * 4 + intro * 2;
    const move = starSpeed * speed * boost * (reduced ? 0 : 1);
    ctx.fillStyle = '#05070d'; ctx.fillRect(0, 0, w, h);
    const rx = (mx - 0.5) * repulsion * 0.04;
    const ry = (my - 0.5) * repulsion * 0.04;
    for (const s of stars) {
      if (!reduced) s.z -= move * (0.35 + s.layer * 0.18) * dt;
      if (s.z <= 0.02) Object.assign(s, makeStar(0.98 + Math.random() * 0.4));
      const persp = 0.12 + s.z * 0.9;
      const sx = cx + ((s.x - rx * (1 - s.z)) / persp) * Math.min(w, h) * 0.55;
      const sy = cy + ((s.y - ry * (1 - s.z)) / persp) * Math.min(w, h) * 0.55;
      if (sx < -40 || sy < -40 || sx > w + 40 || sy > h + 40) continue;
      const depthScale = (1 - s.z) * 2.2 + 0.2;
      const tw = 0.55 + Math.sin(now * 0.004 + s.phase) * twinkle * 0.45;
      const r = s.size * depthScale * (1 + warp * 0.8);
      const alpha = Math.min(1, (1 - s.z) * 1.35 * tw * (0.55 + glow));
      const glowR = r * (2.4 + glow * 3);
      const grd = ctx.createRadialGradient(sx, sy, 0, sx, sy, glowR);
      grd.addColorStop(0, hexA(s.color, alpha));
      grd.addColorStop(0.35, hexA(s.color, alpha * 0.35));
      grd.addColorStop(1, hexA(s.color, 0));
      ctx.fillStyle = grd;
      ctx.beginPath(); ctx.arc(sx, sy, glowR, 0, Math.PI * 2); ctx.fill();
    }
    raf = requestAnimationFrame(tick);
  }
  resize();
  window.addEventListener('resize', resize);
  window.addEventListener('pointermove', (e) => { mx = e.clientX / w; my = e.clientY / h; }, { passive: true });
  window.addEventListener('click', (e) => {
    if (e.target.closest('button,a,input,select,textarea,.card,.sm-scope,.modal')) return;
    if (!reduced) warp = Math.min(1, warp + 0.85);
  });
  raf = requestAnimationFrame(tick);
  return () => { alive = false; cancelAnimationFrame(raf); canvas.remove(); };
}
