import { proxyStatus } from "../proxy-status";

export function GET() {
  return proxyStatus("/health");
}
