// Persistent bridge to the Python worker (python/worker.py).
// Spawned once, kept warm, line-delimited JSON-RPC over stdio.

import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface, type Interface } from "node:readline";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const WORKER = resolve(__dirname, "../python/worker.py");

type Pending = { resolve: (v: unknown) => void; reject: (e: Error) => void };

export class PythonBridge {
  private proc: ChildProcessWithoutNullStreams;
  private rl: Interface;
  private pending = new Map<number, Pending>();
  private nextId = 1;

  constructor(python = process.env.LOGIC_MCP_PYTHON ?? "python3") {
    this.proc = spawn(python, [WORKER], { stdio: ["pipe", "pipe", "pipe"] });
    this.proc.stderr.on("data", (d) =>
      process.stderr.write(`[py] ${d}`)
    );
    this.rl = createInterface({ input: this.proc.stdout });
    this.rl.on("line", (line) => this.onLine(line));
  }

  private onLine(line: string) {
    if (!line.trim()) return;
    let msg: { id?: number; result?: unknown; error?: string };
    try {
      msg = JSON.parse(line);
    } catch {
      process.stderr.write(`[bridge] non-JSON from worker: ${line}\n`);
      return;
    }
    if (msg.id == null) return;
    const p = this.pending.get(msg.id);
    if (!p) return;
    this.pending.delete(msg.id);
    if (msg.error) p.reject(new Error(msg.error));
    else p.resolve(msg.result);
  }

  call(method: string, params: Record<string, unknown> = {}): Promise<any> {
    const id = this.nextId++;
    const payload = JSON.stringify({ id, method, params }) + "\n";
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.proc.stdin.write(payload);
    });
  }

  dispose() {
    this.proc.stdin.end();
    this.proc.kill();
  }
}
