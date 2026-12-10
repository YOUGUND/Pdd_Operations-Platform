/** 轻量 Ghost Cursor：光标后拖一段上升的烟。
 * 思路来自 vue-bits Ghost Cursor（trail / inertia / turbulence / click puff）。
 * 无构建、不挡点击。系统开启「减少动态效果」时不挂载。
 */
export function mountGhostCursor(opts = {}) {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return () => {};
  if (document.querySelector('canvas.ghost-cursor')) return () => {};

  const color = opts.color || '30,200,232';
  const size = opts.size || 72;
  const trailLength = opts.trailLength || 42;
  const inertia = opts.inertia ?? 0.62;
  const turbulence = opts.turbulence ?? 0.45;
  const drift = opts.drift ?? 0.35;

  const canvas = document.createElement('canvas');
  canvas.className = 'ghost-cursor';
  canvas.setAttribute('aria-hidden', 'true');
  Object.assign(canvas.style, {
    position: 'fixed',
    inset: '0',
    width: '100%',
    height: '100%',
    pointerEvents: 'none',
    zIndex: '40',
    mixBlendMode: 'screen',
  });
  document.body.appendChild(canvas);
  const ctx = canvas.getContext('2d');
  const pts = [];
  let tx = innerWidth * 0.35;
  let ty = innerHeight * 0.45;
  let mx = tx;
  let my = ty;
  let puff = 0;
  let alive = true;

  function resize() {
    const dpr = Math.min(2, devicePixelRatio || 1);
    canvas.width = Math.floor(innerWidth * dpr);
    canvas.height = Math.floor(innerHeight * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resize();

  function onMove(e) {
    tx = e.clientX;
    ty = e.clientY;
  }
  function onDown() { puff = 1; }

  addEventListener('pointermove', onMove, { passive: true });
  addEventListener('pointerdown', onDown, { passive: true });
  addEventListener('resize', resize);

  function frame(t) {
    if (!alive) return;
    const dark = !!document.querySelector('.login-wrap');
    canvas.style.mixBlendMode = dark ? 'screen' : 'multiply';
    mx += (tx - mx) * (1 - inertia);
    my += (ty - my) * (1 - inertia);
    const wobble = Math.sin(t / 280) * turbulence * 6;
    pts.unshift({ x: mx + wobble, y: my, life: 1 + puff * 0.6 });
    puff *= 0.9;
    if (pts.length > trailLength) pts.pop();
    ctx.clearRect(0, 0, innerWidth, innerHeight);
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i];
      p.y -= drift + i * 0.02;
      p.x += Math.sin(t / 500 + i * 0.35) * turbulence;
      p.life *= 0.965;
      const fade = p.life * (1 - i / pts.length);
      if (fade < 0.02) continue;
      const r = size * (0.25 + fade) * (dark ? 1.15 : 0.85);
      const g = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r);
      const a = Math.min(0.55, fade * (dark ? 0.42 : 0.22));
      g.addColorStop(0, `rgba(${color},${a})`);
      g.addColorStop(0.45, `rgba(10,110,189,${a * 0.45})`);
      g.addColorStop(1, `rgba(${color},0)`);
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
      ctx.fill();
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  return () => {
    alive = false;
    removeEventListener('pointermove', onMove);
    removeEventListener('pointerdown', onDown);
    removeEventListener('resize', resize);
    canvas.remove();
  };
}
