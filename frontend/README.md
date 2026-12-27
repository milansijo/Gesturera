# React + Vite

This template provides a minimal setup to get React working in Vite with HMR and some ESLint rules.

Currently, two official plugins are available:

- [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react) uses [Oxc](https://oxc.rs)
- [@vitejs/plugin-react-swc](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react-swc) uses [SWC](https://swc.rs/)

## React Compiler

The React Compiler is not enabled on this template because of its impact on dev & build performances. To add it, see [this documentation](https://react.dev/learn/react-compiler/installation).

## Expanding the ESLint configuration

If you are developing a production application, we recommend using TypeScript with type-aware lint rules enabled. Check out the [TS template](https://github.com/vitejs/vite/tree/main/packages/create-vite/template-react-ts) for information on how to integrate TypeScript and [`typescript-eslint`](https://typescript-eslint.io) in your project.

## Server addresses

`npm run dev` talks to a backend on `localhost:8000` (`.env.development`), so local logins never go to production. `npm run build` uses `.env`, which is not in git: set `VITE_API_URL` and `VITE_WS_URL` there. Real environment variables override both files.

## End-to-end tests

`npm run test:e2e` builds to `dist-e2e`, starts the backend (from `../.venv`) on a throwaway SQLite database, and drives installed Chrome with a fake camera. It needs ports 8765, 5173 and 5174 free, and internet access for the MediaPipe files. Screenshots go to `e2e/screenshots`. Pass scenario names to run only some: `npm run test:e2e -- translate`.
