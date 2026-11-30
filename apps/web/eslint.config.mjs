import next from "@next/eslint-plugin-next";
import { defineConfig, globalIgnores } from "eslint/config";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

export default defineConfig([
  globalIgnores([".next/**", "next-env.d.ts"]),
  {
    files: ["**/*.{ts,tsx}"],
    extends: [
      ...tseslint.configs.recommended,
      next.configs["core-web-vitals"],
      reactHooks.configs.flat.recommended,
    ],
  },
  {
    files: ["**/*.mjs"],
    rules: { "no-unused-vars": "error" },
  },
]);
