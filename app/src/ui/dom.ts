/** On a Mac the system draws the window buttons, top left. */
export const MAC = navigator.userAgent.includes("Macintosh");
export const $ = <T extends HTMLElement>(q: string) => document.querySelector<T>(q)!;
export const esc = (s: unknown) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
export const many = (n: number, one: string, more = one + "s") => `${n} ${n === 1 ? one : more}`;

const PATHS: Record<string, string> = {
  plus: "M12 5v14M5 12h14", x: "M6 6l12 12M18 6L6 18", min: "M6 12h12", pin: "M9 4h6l-1 6 3 3H7l3-3-1-6zM12 13v7", back: "M14 6l-6 6 6 6",
  undo: "M9 4L4 9l5 5M4 9h10a5.5 5.5 0 0 1 0 11h-3", redo: "M15 4l5 5-5 5M20 9H10a5.5 5.5 0 0 0 0 11h3", tune: "M4 8h9M17 8h3M4 16h3M11 16h9M15 5.5v5M9 13.5v5",
  play: "M8 5l11 7-11 7z", up: "M6 15l6-6 6 6", down: "M6 9l6 6 6-6", folder: "M4 7h6l2 2h8v9H4z", grip: "M9 6v.01M15 6v.01M9 12v.01M15 12v.01M9 18v.01M15 18v.01",
  wave: "M4 10v4M8 6v12M12 9v6M16 4v16M20 10v4", tick: "M5 12l5 5 9-10", in: "M12 4v11M7 11l5 5 5-5M5 20h14",
  trash: "M4 7h16M10 7V4h4v3M6 7l1 13h10l1-13M10 11v5M14 11v5", drop: "M12 3.5c3.2 4 6 7.3 6 10.6a6 6 0 0 1-12 0c0-3.3 2.8-6.6 6-10.6z",
};
export const ic = (name: string) => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="${PATHS[name]}"/></svg>`;

/** Black or white text, whichever reads better on `hex`. */
export function textOn(hex: string): string {
  const [r, g, b] = [1, 3, 5].map((i) => { const v = parseInt(hex.slice(i, i + 2), 16) / 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.22 ? "#0b0b0b" : "#ffffff";
}
export const paint = (hex: string | null | undefined) => { const c = /^#[0-9a-f]{6}$/i.test(hex ?? "") ? hex! : "#8a8a8a"; return `--c:${c};--on:${textOn(c)}`; };

/** Run `change`, then slide every [data-key] element from where it was to where it is now. */
export function flip(change: () => void, stagger = 9): void {
  const old = new Map<string, { y: number; color: string }>();
  const chip = (el: Element) => { const c = el.querySelector(".chip"); return c ? getComputedStyle(c).backgroundColor : ""; };
  document.querySelectorAll<HTMLElement>("[data-key]").forEach((el) => old.set(el.dataset.key!, { y: el.getBoundingClientRect().y, color: chip(el) }));
  change();
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const seen = innerHeight + 300;
  document.querySelectorAll<HTMLElement>("[data-key]").forEach((el, i) => {
    const was = old.get(el.dataset.key!), y = el.getBoundingClientRect().y;
    const timing = { duration: 620, delay: Math.min(i, 40) * stagger, easing: "cubic-bezier(.2,.9,.25,1)", fill: "backwards" as const };
    if (!was) { el.animate([{ opacity: 0, transform: "scale(.96)" }, { opacity: 1, transform: "none" }], { ...timing, duration: 380 }); return; }
    if (was.y !== y && (Math.abs(y) < seen || Math.abs(was.y) < seen)) {
      const far = Math.max(-seen, Math.min(seen, was.y - y));
      el.animate([{ transform: `translateY(${far}px)` }, { transform: "none" }], timing);
    }
    const c = el.querySelector(".chip"), now = chip(el);
    if (c && was.color && was.color !== now) c.animate([{ background: was.color }, { background: now }], timing);
  });
}
