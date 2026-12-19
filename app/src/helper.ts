/** Starts the Python helper and talks to it: one JSON message per line over stdin/stdout. */
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface } from "node:readline";
import type { Answer, HelperEvent } from "./types";

const LOST: Answer = { ok: false, error: { code: "HELPER_LOST", text: "ptPilot's engine stopped. Your original song file is safe. Try again." } };

export class Helper {
  private child: ChildProcessWithoutNullStreams | null = null;
  private waiting = new Map<number, (a: Answer) => void>();
  private next = 1;
  private crashes: number[] = [];

  constructor(
    private command: { file: string; args: string[]; cwd?: string; env?: NodeJS.ProcessEnv },
    private tell: (e: HelperEvent) => void,
  ) {}

  start(extra: string[], data?: string): void {
    this.stop();
    const child = spawn(this.command.file, [...this.command.args, ...extra], {
      cwd: this.command.cwd, windowsHide: true, env: { ...process.env, ...this.command.env, ...(data ? { PILOT_DATA: data } : {}) },
    });
    this.child = child;
    createInterface({ input: child.stdout }).on("line", (line) => this.hear(line));
    child.stderr.resume();
    child.stdin.on("error", () => {}); // it died; "exit" handles it
    let gone = false;
    const ended = () => {
      if (gone || this.child !== child) return;
      gone = true;
      this.child = null;
      this.failAll();
      const now = Date.now();
      this.crashes = [...this.crashes.filter((t) => now - t < 60_000), now];
      const final = this.crashes.length > 3;
      this.tell({ event: "lost", final });
      if (!final) setTimeout(() => { if (!this.child) this.start(extra, data); }, 500);
    };
    child.on("error", ended);
    child.on("exit", ended);
  }

  stop(): void {
    const child = this.child;
    this.child = null;
    this.failAll();
    child?.stdin.end(); // it exits by itself when its input closes
  }

  ask(what: string, args: object = {}): Promise<Answer> {
    const child = this.child;
    if (!child) return Promise.resolve(LOST);
    return new Promise((done) => {
      const id = this.next++;
      this.waiting.set(id, done);
      child.stdin.write(JSON.stringify({ id, do: what, with: args }) + "\n");
    });
  }

  private failAll(): void {
    for (const done of this.waiting.values()) done(LOST);
    this.waiting.clear();
  }

  private hear(line: string): void {
    let msg;
    try { msg = JSON.parse(line); } catch { return; }
    if (msg.event) return this.tell(msg);
    this.waiting.get(msg.id)?.(msg.ok ? { ok: true, result: msg.result } : { ok: false, error: msg.error });
    this.waiting.delete(msg.id);
  }
}
