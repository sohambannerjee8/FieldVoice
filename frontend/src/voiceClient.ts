import { api } from "./api";
import { AudioIO } from "./audio";

export type VoiceEvent =
  | { type: "ready"; workflow_id: string | null }
  | { type: "transcript"; role: "user" | "agent"; text: string; final: boolean }
  | { type: "draft"; workflow_id: string; result: unknown }
  | { type: "approval_required"; workflow_id: string; readback: string; actions: string[]; challenge_id: string; version: number; canonical_hash: string }
  | { type: "arm_state"; workflow_id: string; armed: boolean; reason: string; message: string }
  | { type: "readback_spoken"; workflow_id: string }
  | { type: "interrupted" }
  | { type: "error"; code: string; message: string };

export class VoiceClient {
  private ws?: WebSocket;
  private io = new AudioIO();
  constructor(private onEvent: (e: VoiceEvent) => void) {}

  get audio() { return this.io; }

  async connect(workflowId?: string): Promise<void> {
    const sess = await api.createSession(workflowId);
    const proto = location.protocol === "https:" ? "wss" : "ws";
    // No credential in the URL: the one-use ticket is the first message after the socket opens.
    this.ws = new WebSocket(`${proto}://${location.host}/ws/voice/${encodeURIComponent(sess.session_id)}`);
    this.ws.binaryType = "arraybuffer";
    await new Promise<void>((resolve, reject) => {
      this.ws!.onopen = () => this.ws!.send(JSON.stringify({ type: "auth", ticket: sess.ws_ticket }));
      this.ws!.onmessage = (ev) => {
        if (typeof ev.data === "string" && JSON.parse(ev.data).type === "authenticated") resolve();
      };
      this.ws!.onclose = () => reject(new Error("Voice authentication failed"));
      this.ws!.onerror = () => reject(new Error("WebSocket failed"));
    });
    this.ws.onmessage = (ev) => {
      if (typeof ev.data === "string") {
        const msg = JSON.parse(ev.data) as VoiceEvent;
        if (msg.type === "arm_state" && msg.armed) this.io.flushPlayback();
        this.onEvent(msg);
      } else {
        this.io.playChunk(ev.data as ArrayBuffer);
      }
    };
    this.ws.onclose = () => this.onEvent({ type: "error", code: "closed", message: "Voice session ended." });
    await this.io.startCapture((pcm) => this.ws?.readyState === 1 && this.ws.send(pcm));
  }

  sendText(text: string): void {
    this.ws?.send(JSON.stringify({ type: "text", text }));
  }
  endTurn(): void { this.ws?.send(JSON.stringify({ type: "end_turn" })); }
  setMuted(m: boolean): void { this.io.muted = m; }

  disconnect(): void {
    try { this.ws?.send(JSON.stringify({ type: "stop" })); } catch { /* closed */ }
    this.ws?.close();
    this.io.stop();
  }
}
