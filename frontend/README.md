# NodeGarden frontend

The React and TypeScript application runs in the browser. Vite builds the
assets served by nginx. The [frontend documentation map](../docs/frontend/README.md)
links screens to their product contracts.

## Check a change

Use Node.js 22 as in the [frontend CI job](../.github/workflows/ci.yml).
From this directory, install the locked dependencies and run the checks.

```sh
npm ci
npm run build
npm run lint
```

For changes to Welcome, the example gardens or first setup, also run the
focused checks below. The [package scripts](package.json) list the other
contract tests.

```sh
npm run test:first-entry
npm run test:explore
npm run test:setup-journey
npm run test:first-outcome
```

## Find the right code

- [Document entry](src/app/entry.ts) chooses between the isolated Explore
  examples and the installation. Keep demo navigation independent of Hub
  reads, device actions and installation drafts.
- [Routes](src/app/routes.tsx) define navigation in the installed application.
- [Token values](src/styles/tokens.css) implement the
  [design token contract](../docs/frontend/DESIGN_TOKENS.md).
- The [reference gallery](src/design-system/README.md) records the design
  work. Check the [isolation test](scripts/test-ds-v2-isolation.mjs) for
  the imports allowed in production.

For a browser walkthrough, see [Your first visit](../docs/user-guide/getting-started.md).
For integration work, use a [separate development stack](../docs/dev/local-stack.md).
