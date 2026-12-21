import type { NextConfig } from "next";

const config: NextConfig = {
  allowedDevOrigins: ["127.0.0.1"],
  logging: {
    incomingRequests: {
      ignore: [/^\/api\/(?:auth|connections\/google|v1\/(?:gmail|calendar|approvals|speech))(?:[/?]|$)/],
    },
  },
};

export default config;
