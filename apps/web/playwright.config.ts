import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  use: {
    baseURL: "http://127.0.0.1:13132",
    channel: process.env.OPSPILOT_LIVE_MICROPHONE === "1" ? process.env.OPSPILOT_VOICE_TEST_CHANNEL : undefined,
  },
  webServer: [
    { command: "node e2e/fake-api.mjs", url: "http://127.0.0.1:13131/health" },
    {
      command: "npm run start -- --hostname 127.0.0.1 --port 13132",
      url: "http://127.0.0.1:13132",
      env: { OPSPILOT_API_URL: "http://127.0.0.1:13131" },
    },
  ],
});
