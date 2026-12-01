// Lint rules for the UI: JavaScript's and TypeScript's recommended rules, and the rules of
// React hooks (hooks only at the top level, complete effect dependencies).
import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  reactHooks.configs.flat.recommended,
);
