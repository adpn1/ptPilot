/** The little pilot. One drawing; the mood class decides what shows and moves (style.css). */
export type Mood = "idle" | "sleep" | "work" | "happy" | "worry" | "listen";

export function pilot(mood: Mood, size: number): string {
  return `<svg class="pilot ${mood}" width="${size}" height="${size}" viewBox="0 0 120 120" aria-hidden="true">
  <g class="bob">
    <g class="scarf"><path d="M84 99 Q100 88 119 98 Q110 102 113 111 Q98 103 84 109Z" fill="#E9BF55"/><path d="M78 99 Q92 96 104 106 Q96 108 96 115 Q86 107 76 108Z" fill="#F9DFA0"/></g>
    <path d="M17 64 A43 43 0 0 1 103 64 L103 80 Q103 94 93 94 L27 94 Q17 94 17 80Z" fill="#1c1410"/>
    <path d="M60 21 V46" stroke="#5b4636" stroke-width="2.4" stroke-dasharray="4 3.4"/>
    <path d="M32 70 Q32 47 60 47 Q88 47 88 70 Q88 100 60 100 Q32 100 32 70Z" fill="#F04E23" stroke="#FFF6E2" stroke-width="7"/>
    <circle cx="23.5" cy="80" r="3" fill="#F9DFA0"/><circle cx="96.5" cy="80" r="3" fill="#F9DFA0"/>
    <path d="M30 95 Q60 109 90 95 Q97 99 92 106 Q60 119 28 106 Q23 99 30 95Z" fill="#F9DFA0"/>
    <g class="eyes"><ellipse cx="48" cy="71" rx="7.5" ry="9" fill="#fff"/><ellipse cx="72" cy="71" rx="7.5" ry="9" fill="#fff"/>
      <g class="pupils"><circle cx="48" cy="72" r="4.6" fill="#111"/><circle cx="72" cy="72" r="4.6" fill="#111"/><circle cx="49.6" cy="70.3" r="1.4" fill="#fff"/><circle cx="73.6" cy="70.3" r="1.4" fill="#fff"/></g></g>
    <g class="shut" fill="none" stroke="#111" stroke-width="3.4" stroke-linecap="round"><path d="M41 72 q7 5 14 0"/><path d="M65 72 q7 5 14 0"/></g>
    <g class="joy" fill="none" stroke="#111" stroke-width="3.8" stroke-linecap="round"><path d="M41 74 q7 -10 14 0"/><path d="M65 74 q7 -10 14 0"/></g>
    <g class="goggles"><path d="M19 47 Q60 25 101 47" fill="none" stroke="#F9DFA0" stroke-width="5"/>
      <rect x="33" y="27" width="25" height="21" rx="10" fill="#BFE3F7" stroke="#F9DFA0" stroke-width="4.5"/><rect x="62" y="27" width="25" height="21" rx="10" fill="#BFE3F7" stroke="#F9DFA0" stroke-width="4.5"/>
      <path d="M39 38 l7 -6 M68 38 l7 -6" stroke="#fff" stroke-width="3" stroke-linecap="round"/></g>
    <g class="cans"><path d="M19 62 Q18 14 60 14 Q102 14 101 62" fill="none" stroke="#2F6BFF" stroke-width="6"/><rect x="8" y="56" width="18" height="30" rx="9" fill="#2F6BFF"/><rect x="94" y="56" width="18" height="30" rx="9" fill="#2F6BFF"/></g>
  </g>
  <g class="zzz" font-family="Archivo Variable" font-weight="800" fill="#111"><text x="92" y="34" font-size="15">z</text><text x="102" y="20" font-size="11">z</text></g>
  <path class="sweat" d="M98 40 q6 9 0 12 q-6 -3 0 -12Z" fill="#2F6BFF"/>
</svg>`;
}

/** Eyes follow the mouse: inside the window by its own events, outside by `outside` (from the main process). */
export function watchMouse(outside: (look: (x: number, y: number) => void) => void): void {
  const look = (x: number, y: number) => document.querySelectorAll<SVGElement>(".pilot").forEach((el) => {
    const box = el.getBoundingClientRect();
    const dx = x - box.x - box.width / 2, dy = y - box.y - box.height * 0.6;
    const far = Math.hypot(dx, dy) || 1, reach = Math.min(3, far / 40);
    el.style.setProperty("--ex", `${(dx / far) * reach}px`);
    el.style.setProperty("--ey", `${(dy / far) * reach}px`);
  });
  addEventListener("mousemove", (e) => look(e.clientX, e.clientY));
  outside(look);
}
