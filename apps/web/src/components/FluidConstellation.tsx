"use client";

import { useEffect, useRef } from "react";

export type ConstellationMode = "starburst" | "cluster";

interface FluidConstellationProps {
  mode: ConstellationMode;
  onToggleMode?: () => void;
  className?: string;
}

interface NodeItem {
  angle: number;
  baseRadius: number;
  size: number;
  speed: number;
  phase: number;
  clusterX: number;
  clusterY: number;
  x: number;
  y: number;
  vx: number;
  vy: number;
  role: "mono" | "accent" | "silver";
  isFocus?: boolean;
  label?: string;
}

const NODE_COUNT = 78;

const TELEMETRY_LABELS = [
  "VERIFIED DOC · PAGE CITED",
  "PGVECTOR + FTS · HYBRID LANE",
  "ABSTAIN FLOOR · ACTIVE",
  "APPROVED CORPUS · READY",
];

function createNodes(): NodeItem[] {
  const nodes: NodeItem[] = [];
  for (let i = 0; i < NODE_COUNT; i++) {
    // Deterministic seeded-style distribution so the constellation always looks curated.
    const t = (i + 0.5) / NODE_COUNT;
    const goldenAngle = i * 2.399963229728653;
    const ring = 0.24 + 0.72 * Math.sqrt((i + 1) / NODE_COUNT);
    const jitter = Math.sin(i * 12.9898) * 0.08;
    const baseRadius = Math.max(0.18, Math.min(0.98, ring + jitter));
    const size =
      i % 19 === 0
        ? 9.5
        : i % 11 === 0
          ? 6.2
          : i % 5 === 0
            ? 4.0
            : 2.3 + (i % 3) * 0.65;

    let role: NodeItem["role"] = "mono";
    if (i === 19 || i === 41 || i === 62) role = "accent";
    else if (i % 7 === 0) role = "silver";

    const clusterAngle = goldenAngle * 1.15;
    const clusterDist = 0.09 + 0.42 * Math.pow(Math.sin(t * Math.PI * 1.3), 2) + (i % 5) * 0.06;

    nodes.push({
      angle: goldenAngle,
      baseRadius,
      size,
      speed: (i % 2 === 0 ? 1 : -1) * (0.045 + (i % 7) * 0.011),
      phase: i * 0.73,
      clusterX: Math.cos(clusterAngle) * clusterDist,
      clusterY: Math.sin(clusterAngle) * clusterDist * 0.92,
      x: Math.cos(goldenAngle) * baseRadius * 0.5,
      y: Math.sin(goldenAngle) * baseRadius * 0.5,
      vx: 0,
      vy: 0,
      role,
      isFocus: i === 19,
      label:
        i === 41
          ? TELEMETRY_LABELS[0]
          : i === 62
            ? TELEMETRY_LABELS[1]
            : undefined,
    });
  }
  return nodes;
}

export default function FluidConstellation({
  mode,
  className = "",
}: FluidConstellationProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const modeRef = useRef<ConstellationMode>(mode);
  const pointerRef = useRef<{ x: number; y: number; active: boolean }>({
    x: 0,
    y: 0,
    active: false,
  });

  useEffect(() => {
    modeRef.current = mode;
  }, [mode]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const nodes = createNodes();
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let isDark = document.documentElement.dataset.theme !== "light";

    const themeObserver = new MutationObserver(() => {
      isDark = document.documentElement.dataset.theme !== "light";
    });
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });

    let width = 0;
    let height = 0;
    let dpr = 1;

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, rect.width);
      height = Math.max(1, rect.height);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();

    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(canvas);

    const onPointerMove = (e: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      pointerRef.current.x = e.clientX - rect.left;
      pointerRef.current.y = e.clientY - rect.top;
      pointerRef.current.active = true;
    };
    const onPointerLeave = () => {
      pointerRef.current.active = false;
    };

    canvas.addEventListener("pointermove", onPointerMove);
    canvas.addEventListener("pointerleave", onPointerLeave);

    let raf = 0;
    const startTime = performance.now();
    let labelIndex = 0;
    let lastSwap = startTime;

    const drawFrame = (now: number) => {
      const elapsed = reduceMotion ? 1.2 : (now - startTime) * 0.001;
      if (!reduceMotion && now - lastSwap > 4600) {
        labelIndex = (labelIndex + 1) % TELEMETRY_LABELS.length;
        lastSwap = now;
      }

      ctx.clearRect(0, 0, width, height);

      const cx = width * 0.5;
      const cy = height * 0.5;
      const maxR = Math.min(width, height) * 0.43;
      const currentMode = modeRef.current;

      // Subtle atmospheric center glow
      const halo = ctx.createRadialGradient(cx, cy, maxR * 0.02, cx, cy, maxR * 1.1);
      if (isDark) {
        halo.addColorStop(0, currentMode === "starburst" ? "rgba(255,255,255,0.06)" : "rgba(255,255,255,0.035)");
        halo.addColorStop(0.55, "rgba(239,90,0,0.025)");
        halo.addColorStop(1, "rgba(0,0,0,0)");
      } else {
        halo.addColorStop(0, currentMode === "starburst" ? "rgba(17,17,16,0.045)" : "rgba(17,17,16,0.02)");
        halo.addColorStop(1, "rgba(255,255,255,0)");
      }
      ctx.fillStyle = halo;
      ctx.fillRect(0, 0, width, height);

      // Faint architectural orbit guide ring
      ctx.beginPath();
      ctx.arc(cx, cy, maxR * (currentMode === "starburst" ? 0.88 : 0.62), 0, Math.PI * 2);
      ctx.strokeStyle = isDark ? "rgba(255,255,255,0.055)" : "rgba(17,17,16,0.055)";
      ctx.lineWidth = 1;
      ctx.stroke();

      const inkMain = isDark ? "rgba(245, 245, 243, 0.92)" : "rgba(17, 17, 16, 0.90)";
      const inkSilver = isDark ? "rgba(190, 194, 202, 0.72)" : "rgba(95, 97, 102, 0.72)";
      const lineBase = isDark ? "rgba(255, 255, 255, 0.11)" : "rgba(17, 17, 16, 0.10)";
      const lineCluster = isDark ? "rgba(255, 255, 255, 0.085)" : "rgba(17, 17, 16, 0.08)";
      const accentHex = "#ef5a00";

      // Update physics positions
      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        const breath = 1 + Math.sin(elapsed * 0.9 + n.phase) * 0.045;
        let tx = 0;
        let ty = 0;

        if (currentMode === "starburst") {
          const a = n.angle + elapsed * n.speed * 0.32;
          const r = n.baseRadius * maxR * breath;
          tx = cx + Math.cos(a) * r;
          ty = cy + Math.sin(a) * r;
        } else {
          // Fluid drifting organic swarm
          const driftX = Math.sin(elapsed * 0.65 + n.phase * 1.4) * maxR * 0.14;
          const driftY = Math.cos(elapsed * 0.58 + n.phase * 1.1) * maxR * 0.14;
          const swirl = elapsed * 0.22;
          const rx = n.clusterX * Math.cos(swirl) - n.clusterY * Math.sin(swirl);
          const ry = n.clusterX * Math.sin(swirl) + n.clusterY * Math.cos(swirl);
          tx = cx + rx * maxR * 1.35 + driftX;
          ty = cy + ry * maxR * 1.35 + driftY;
        }

        // Fluid pointer repulsion/swirl field
        if (pointerRef.current.active) {
          const dx = tx - pointerRef.current.x;
          const dy = ty - pointerRef.current.y;
          const dist = Math.hypot(dx, dy);
          const influence = Math.max(85, maxR * 0.42);
          if (dist < influence && dist > 0.001) {
            const push = (1 - dist / influence) * 34;
            tx += (dx / dist) * push + (-dy / dist) * push * 0.35;
            ty += (dy / dist) * push + (dx / dist) * push * 0.35;
          }
        }

        if (reduceMotion) {
          n.x = tx;
          n.y = ty;
        } else {
          const ax = (tx - n.x) * 0.055;
          const ay = (ty - n.y) * 0.055;
          n.vx = (n.vx + ax) * 0.80;
          n.vy = (n.vy + ay) * 0.80;
          n.x += n.vx;
          n.y += n.vy;
        }
      }

      // Draw connections
      if (currentMode === "starburst") {
        ctx.strokeStyle = lineBase;
        ctx.lineWidth = 0.8;
        ctx.beginPath();
        for (let i = 0; i < nodes.length; i++) {
          const n = nodes[i];
          ctx.moveTo(cx, cy);
          ctx.lineTo(n.x, n.y);
        }
        ctx.stroke();

        // Cross-links between close neighbors
        ctx.strokeStyle = isDark ? "rgba(255,255,255,0.045)" : "rgba(17,17,16,0.045)";
        ctx.beginPath();
        for (let i = 0; i < nodes.length; i++) {
          const a = nodes[i];
          for (let j = i + 1; j < Math.min(nodes.length, i + 5); j++) {
            const b = nodes[j];
            const d = Math.hypot(a.x - b.x, a.y - b.y);
            if (d < maxR * 0.34) {
              ctx.moveTo(a.x, a.y);
              ctx.lineTo(b.x, b.y);
            }
          }
        }
        ctx.stroke();
      } else {
        ctx.strokeStyle = lineCluster;
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        for (let i = 0; i < nodes.length; i++) {
          const a = nodes[i];
          for (let j = i + 1; j < nodes.length; j++) {
            const b = nodes[j];
            const d = Math.hypot(a.x - b.x, a.y - b.y);
            if (d < maxR * 0.30) {
              ctx.moveTo(a.x, a.y);
              ctx.lineTo(b.x, b.y);
            }
          }
        }
        ctx.stroke();
      }

      // Central hub node
      ctx.beginPath();
      ctx.arc(cx, cy, currentMode === "starburst" ? 4.2 : 3.0, 0, Math.PI * 2);
      ctx.fillStyle = inkMain;
      ctx.fill();

      // Draw particles
      let pillAnchor: NodeItem | null = null;
      for (let i = 0; i < nodes.length; i++) {
        const n = nodes[i];
        const useAccent = currentMode === "starburst" && n.role === "accent";
        const useSilver = currentMode === "starburst" && n.role === "silver";

        if (n.isFocus && currentMode === "starburst") {
          const pulse = (Math.sin(elapsed * 2.8) + 1) * 0.5;
          const ringR = n.size + 6 + pulse * 8;
          ctx.beginPath();
          ctx.arc(n.x, n.y, ringR, 0, Math.PI * 2);
          ctx.strokeStyle = `rgba(239, 90, 0, ${0.72 - pulse * 0.42})`;
          ctx.lineWidth = 1.6;
          ctx.stroke();

          ctx.beginPath();
          ctx.arc(n.x, n.y, n.size + 2.5, 0, Math.PI * 2);
          ctx.strokeStyle = "rgba(239, 90, 0, 0.35)";
          ctx.lineWidth = 1;
          ctx.stroke();
        }

        ctx.beginPath();
        ctx.arc(n.x, n.y, n.size, 0, Math.PI * 2);
        ctx.fillStyle = useAccent ? accentHex : useSilver ? inkSilver : inkMain;
        ctx.fill();

        if (i === 41 && currentMode === "starburst") {
          pillAnchor = n;
        }
      }

      // Floating telemetry glass pill anchored to an active outer node (Antimetal motif)
      if (pillAnchor && width > 320) {
        const text = TELEMETRY_LABELS[labelIndex];
        ctx.font = '500 10px "Geist Mono", ui-monospace, SFMono-Regular, Menlo, monospace';
        const metrics = ctx.measureText(text);
        const padX = 11;
        const pillH = 24;
        const dotSpace = 12;
        const pillW = metrics.width + padX * 2 + dotSpace;

        let px = pillAnchor.x + 14;
        let py = pillAnchor.y - pillH / 2;
        if (px + pillW > width - 8) px = pillAnchor.x - pillW - 14;
        if (px < 8) px = 8;
        if (py < 8) py = 8;
        if (py + pillH > height - 8) py = height - pillH - 8;

        ctx.save();
        ctx.beginPath();
        ctx.roundRect(px, py, pillW, pillH, 999);
        ctx.fillStyle = isDark ? "rgba(12, 12, 14, 0.94)" : "rgba(255, 255, 255, 0.96)";
        ctx.fill();
        ctx.strokeStyle = isDark ? "rgba(255, 255, 255, 0.16)" : "rgba(17, 17, 16, 0.12)";
        ctx.lineWidth = 1;
        ctx.stroke();

        // Small glowing accent indicator dot
        ctx.beginPath();
        ctx.arc(px + padX + 2, py + pillH / 2, 2.8, 0, Math.PI * 2);
        ctx.fillStyle = accentHex;
        ctx.fill();

        ctx.fillStyle = isDark ? "rgba(245, 245, 243, 0.92)" : "rgba(17, 17, 16, 0.92)";
        ctx.textBaseline = "middle";
        ctx.fillText(text, px + padX + dotSpace, py + pillH / 2 + 0.5);
        ctx.restore();
      }

      if (!reduceMotion) {
        raf = requestAnimationFrame(drawFrame);
      }
    };

    raf = requestAnimationFrame(drawFrame);

    return () => {
      cancelAnimationFrame(raf);
      resizeObserver.disconnect();
      themeObserver.disconnect();
      canvas.removeEventListener("pointermove", onPointerMove);
      canvas.removeEventListener("pointerleave", onPointerLeave);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className={`constellation-canvas ${className}`}
      aria-label="Interactive knowledge node constellation"
      role="img"
    />
  );
}
