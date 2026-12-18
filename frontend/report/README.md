# Report frontend

React + TypeScript workspace for the local, read-only xeval report viewer.

```sh
npm ci --ignore-scripts
npm run typecheck
npm test
npm run format:check
npm run build
npm run check
```

React DOM mounts `src/app.tsx`. TypeScript strict checks React, state/API modules
and TypeScript tests; `src/types.ts` defines the backend projections and component contracts.
TanStack Table core controls one shared column model for Task and Trial rows.

`build.mjs` bundles the production runtime and CSS into
`../../src/xeval/viewer/static/`, copies the local Inter font, and records runtime
licenses. `check` verifies those artifacts byte for byte after type checking.
Builds remove obsolete files from the static directory, preserving `index.html`;
checks reject unexpected files. TypeScript rejects unused declarations and parameters.
From the repository root, `make build` and `make executable` install locked frontend
dependencies and rebuild these assets before packaging. The Linux Docker build
does the same in a separate Node.js stage.
The Python report server serves the compiled assets; running a packaged report
requires neither Node nor an internet connection.

Saved Trace, Scoring, Evidence and comparison rendering live in the imported
`src/saved-content.ts` module with typed public contracts. React owns the host
container and section tabs; the module owns its content descendants. It is bundled
into dashboard.js and has no window global or separate static-script dependency.
Its DOM regression tests and TypeScript state/API tests run together via npm test.

See [UX architecture](../../docs/ux-architecture.md) for interaction and data scopes.
