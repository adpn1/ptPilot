/** Tiny interface sounds, made on the spot. Off when the user turns them off. */
let ctx: AudioContext | null = null;
let on = true;
export const setSounds = (v: boolean) => { on = v; };

function note(freq: number, at: number, length: number, loud: number): void {
  const t = ctx!.currentTime + at, osc = ctx!.createOscillator(), gain = ctx!.createGain();
  osc.type = "triangle";
  osc.frequency.value = freq;
  gain.gain.setValueAtTime(0, t);
  gain.gain.linearRampToValueAtTime(loud, t + 0.008);
  gain.gain.exponentialRampToValueAtTime(0.0001, t + length);
  osc.connect(gain).connect(ctx!.destination);
  osc.start(t);
  osc.stop(t + length);
}
export function play(kind: "tap" | "place" | "done" | "back" | "oops", step = 0): void {
  if (!on) return;
  ctx ??= new AudioContext();
  if (kind === "tap") note(520, 0, 0.05, 0.035);
  if (kind === "place") { const f = 392 * 2 ** ([0, 2, 4, 7, 9, 12][step % 6] / 12); note(f, 0, 0.16, 0.06); note(f * 2, 0.03, 0.12, 0.025); }
  if (kind === "done") [523, 659, 784, 1047].forEach((f, i) => note(f, i * 0.085, 0.34, 0.06));
  if (kind === "back") [660, 494].forEach((f, i) => note(f, i * 0.08, 0.18, 0.05));
  if (kind === "oops") [330, 247].forEach((f, i) => note(f, i * 0.12, 0.25, 0.05));
}
