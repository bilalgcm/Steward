// The vault as a living graph behind the voice page, like Obsidian's graph view.
//
// Each note is a dot and each [[link]] a line. The dots find their places with a small force
// simulation: linked notes pull together, all notes push apart, and everything is pulled
// gently to the middle. Once it has settled, the dots only drift a little, which costs
// almost nothing. Notes Steward reads for an answer light up for a while.
//
//   const graph = new VaultGraph(canvas);
//   graph.load({ nodes: [{ id, name }], links: [[id, id]] });
//   graph.setMood(() => "idle" | "listening" | "thinking" | "speaking");  // asked every frame
//   graph.highlight(["Projects/Half marathon.md"]);

const SETTLE_STEPS = 300;     // simulation steps before the graph holds still
const HIGHLIGHT_MS = 12000;   // how long a note Steward used stays lit
const LABEL_LIMIT = 8;        // most names shown at once (only for lit notes)

export class VaultGraph {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.nodes = [];
    this.links = [];
    this.mood = () => "idle";
    this.lit = new Map();     // node id -> time it was lit
    this.step = 0;
    this.still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.resize();
    addEventListener("resize", () => this.resize());
    requestAnimationFrame((t) => this.frame(t));
  }

  load({ nodes, links }) {
    const byId = new Map();
    this.nodes = nodes.map((node, i) => {
      // start on a spiral so the layout is the same every time for the same vault
      const angle = i * 2.399963, radius = 12 * Math.sqrt(i + 1);
      const item = { ...node, x: Math.cos(angle) * radius, y: Math.sin(angle) * radius,
                     vx: 0, vy: 0, degree: 0, phase: (i * 0.618) % 1 * Math.PI * 2 };
      byId.set(node.id, item);
      return item;
    });
    this.links = links.map(([a, b]) => [byId.get(a), byId.get(b)]).filter(([a, b]) => a && b);
    for (const [a, b] of this.links) { a.degree++; b.degree++; }
    this.byId = byId;
    this.step = 0;
    this.scale = 0;
  }

  setMood(mood) { this.mood = typeof mood === "function" ? mood : () => mood; }

  highlight(ids) {
    const now = performance.now();
    for (const id of ids) if (this.byId?.has(id)) this.lit.set(id, now);
  }

  resize() {
    const ratio = devicePixelRatio || 1;
    this.width = innerWidth;
    this.height = innerHeight;
    this.canvas.width = this.width * ratio;
    this.canvas.height = this.height * ratio;
    this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  // One step of the force simulation. Runs only until the graph has settled.
  simulate() {
    const nodes = this.nodes, cool = 1 - this.step / SETTLE_STEPS;
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {  // every pair pushes apart
        const b = nodes[j];
        let dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy + 0.01;
        if (d2 > 90000) continue;  // far apart: too weak to matter
        const f = 900 / d2;
        a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f;
      }
    }
    for (const [a, b] of this.links) {  // links pull like springs
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
      const f = (d - 45) * 0.02 / d;
      a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f;
    }
    for (const node of nodes) {
      node.vx -= node.x * 0.004; node.vy -= node.y * 0.004;  // gently to the middle
      node.x += node.vx * cool; node.y += node.vy * cool;
      node.vx *= 0.6; node.vy *= 0.6;
    }
    this.step++;
  }

  frame(time) {
    requestAnimationFrame((t) => this.frame(t));
    if (document.hidden) return;
    if (this.step < SETTLE_STEPS) for (let k = 0; k < 3 && this.step < SETTLE_STEPS; k++) this.simulate();

    const { ctx, width, height } = this;
    ctx.clearRect(0, 0, width, height);
    if (!this.nodes.length) return;

    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    const ink = dark ? "200, 205, 230" : "60, 65, 90";
    const accent = "120, 150, 255";
    const now = performance.now();
    const seconds = this.still ? 0 : time / 1000;

    // fit the graph to the window (eased, so it does not jump while it settles), with a slow breath
    let extent = 1;
    for (const node of this.nodes) extent = Math.max(extent, Math.abs(node.x), Math.abs(node.y));
    const target = Math.min(width, height) * 0.42 / extent;
    this.scale = this.scale ? this.scale + (target - this.scale) * 0.08 : target;
    const scale = this.scale * (1 + 0.015 * Math.sin(seconds * 0.4));
    const cx = width / 2, cy = height / 2;

    // how lively the whole graph looks right now
    const glow = { idle: 0, listening: 0.35, thinking: 0.6 + 0.4 * Math.sin(seconds * 4), speaking: 0.5 }[this.mood()] ?? 0;

    const pos = (node) => {
      const drift = this.still ? 0 : 3;
      return [cx + node.x * scale + Math.sin(seconds * 0.5 + node.phase) * drift,
              cy + node.y * scale + Math.cos(seconds * 0.43 + node.phase) * drift];
    };
    const light = (node) => {
      const at = this.lit.get(node.id);
      if (at === undefined) return 0;
      const left = 1 - (now - at) / HIGHLIGHT_MS;
      if (left <= 0) { this.lit.delete(node.id); return 0; }
      return left;
    };

    // links
    ctx.lineWidth = 1;
    for (const [a, b] of this.links) {
      const l = Math.max(light(a), light(b));
      ctx.strokeStyle = l ? `rgba(${accent}, ${0.25 + 0.5 * l})` : `rgba(${ink}, ${0.10 + 0.08 * glow})`;
      const [ax, ay] = pos(a), [bx, by] = pos(b);
      ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
    }

    // notes
    const labels = [];
    for (const node of this.nodes) {
      const [x, y] = pos(node);
      const l = light(node);
      const r = (2 + Math.sqrt(node.degree) * 1.3) * (1 + 0.6 * l);
      if (l || glow) {
        const halo = r * (3 + 3 * l);
        const gradient = ctx.createRadialGradient(x, y, 0, x, y, halo);
        gradient.addColorStop(0, `rgba(${accent}, ${0.35 * Math.max(l, glow * 0.25)})`);
        gradient.addColorStop(1, `rgba(${accent}, 0)`);
        ctx.fillStyle = gradient;
        ctx.beginPath(); ctx.arc(x, y, halo, 0, Math.PI * 2); ctx.fill();
      }
      ctx.fillStyle = l ? `rgba(${accent}, ${0.6 + 0.4 * l})` : `rgba(${ink}, ${0.35 + 0.15 * glow})`;
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
      if (l && labels.length < LABEL_LIMIT) labels.push([node.name, x, y + r + 13, l]);
    }

    // names, only for the notes Steward just used
    ctx.font = "12px system-ui, sans-serif";
    ctx.textAlign = "center";
    for (const [name, x, y, l] of labels) {
      ctx.fillStyle = `rgba(${ink}, ${0.9 * l})`;
      ctx.fillText(name, x, y);
    }
  }
}
