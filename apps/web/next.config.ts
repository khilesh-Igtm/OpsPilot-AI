import type { NextConfig } from "next";

const config: NextConfig = {
  logging: {
    incomingRequests: {
      ignore: [/^\/api\/(?:auth|connections\/google|v1\/gmail)(?:[/?]|$)/],
    },
  },
};

export default config;
