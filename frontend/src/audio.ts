// Mic capture -> 16 kHz PCM16 mono; playback of ordered 24 kHz PCM16 chunks.
// Resampling is linear; good enough for speech and keeps the worklet simple.

export class AudioIO {
  private ctxIn?: AudioContext;
  private ctxOut?: AudioContext;
  private stream?: MediaStream;
  private node?: ScriptProcessorNode;
  private playHead = 0;
  muted = false;

  async startCapture(onChunk: (pcm16: ArrayBuffer) => void): Promise<void> {
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    this.ctxIn = new AudioContext();
    const src = this.ctxIn.createMediaStreamSource(this.stream);
    this.node = this.ctxIn.createScriptProcessor(4096, 1, 1);
    const inRate = this.ctxIn.sampleRate;
    src.connect(this.node);
    this.node.connect(this.ctxIn.destination);
    this.node.onaudioprocess = (e) => {
      if (this.muted) return;
      onChunk(downsampleTo16kPCM(e.inputBuffer.getChannelData(0), inRate));
    };
  }

  playChunk(pcm16: ArrayBuffer): void {
    if (!this.ctxOut) this.ctxOut = new AudioContext();
    const view = new DataView(pcm16);
    const n = Math.floor(pcm16.byteLength / 2);
    const buf = this.ctxOut.createBuffer(1, n, 24000);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < n; i++) ch[i] = view.getInt16(i * 2, true) / 32768;
    const s = this.ctxOut.createBufferSource();
    s.buffer = buf;
    s.connect(this.ctxOut.destination);
    const now = this.ctxOut.currentTime;
    this.playHead = Math.max(this.playHead, now);
    s.start(this.playHead);
    this.playHead += buf.duration;
  }

  flushPlayback(): void {
    this.playHead = this.ctxOut?.currentTime ?? 0;
  }

  stop(): void {
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    this.ctxIn?.close();
    this.node = undefined;
    this.stream = undefined;
    this.ctxIn = undefined;
  }
}

export function downsampleTo16kPCM(input: Float32Array, inRate: number): ArrayBuffer {
  const ratio = inRate / 16000;
  const outLen = Math.floor(input.length / ratio);
  const out = new DataView(new ArrayBuffer(outLen * 2));
  for (let i = 0; i < outLen; i++) {
    const s = Math.max(-1, Math.min(1, input[Math.floor(i * ratio)]));
    out.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return out.buffer;
}
