# Traffic Orchestra — web interface

The Next.js 16 frontend for Traffic Orchestra. It is built as a **static export** (`out/`), which the FastAPI
backend serves. Setup, usage and licences are in the [main README](../README.md).

```bash
npm ci
npm run build       # static export to out/ (setup scripts do this for you)
npm test            # node --test unit tests (letterbox and click-to-pixel mapping, line geometry)
npm run lint
npm run typecheck
```

For live UI development, start the API first (`python -m traffic_orchestra serve` from the project root, on :8000),
then run `npm run dev`. The dev server proxies `/api` to it on :3000.
