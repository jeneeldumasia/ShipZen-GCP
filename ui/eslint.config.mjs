// ESLint 9 flat config. `next lint` was removed in Next.js 16, so `npm run lint`
// runs ESLint directly with Next's own rule sets.
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const config = [
  ...nextVitals,
  ...nextTs,
  {
    rules: {
      // New in eslint-plugin-react-hooks 7 (React Compiler rules). The app
      // still has a few "load data when the component mounts" effects that
      // set state directly; they work, but are reported until they move to a
      // different pattern. Warn, so CI shows them without failing on them.
      "react-hooks/set-state-in-effect": "warn",
    },
  },
  { ignores: [".next/**", "node_modules/**", "next-env.d.ts"] },
];

export default config;
