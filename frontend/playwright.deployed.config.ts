import { defineConfig, devices } from "@playwright/test";
import path from "node:path";
import { fileURLToPath } from "node:url";
const __dirname = path.dirname(fileURLToPath(import.meta.url));

// Opt-in: runs against the DEPLOYED app with the real Gemini Live model.
// Chromium's fake mic plays a synthetic speech file through the real getUserMedia path.
const wav = path.resolve(__dirname, "../spikes/fixtures/browser_script.wav");
const chromeArgs = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
  `--use-file-for-fake-audio-capture=${wav}%noloop`, "--autoplay-policy=no-user-gesture-required"];

export default defineConfig({
  testDir: "./e2e/deployed",
  timeout: 240_000,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.FV_BASE_URL || "https://fieldvoice-683025029361.asia-south1.run.app",
    permissions: ["microphone"],
    launchOptions: { args: chromeArgs },
    video: "off",
    trace: "off",
  },
  projects: [
    { name: "mobile-pixel7", use: { ...devices["Pixel 7"] } },
    { name: "desktop-chrome", use: { ...devices["Desktop Chrome"] } },
  ],
});
