# TokenPilot Dashboard

A minimal Next.js 14 dashboard for the TokenPilot gateway. It reads
from `/v1/analytics/*` and renders per-day cost / savings /
cache-hit-rate / router-tier / top-model charts.

## Stack

- Next.js 14 (App Router) + TypeScript
- Tailwind CSS
- [Recharts](https://recharts.org) for charts
- [SWR](https://swr.vercel.app) for data fetching

## Local development

```bash
# 1) Make sure the gateway is running.
cd ../gateway
docker compose up -d postgres    # or: docker compose up -d
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload --port 8080

# 2) Start the dashboard in a separate terminal.
cd ../dashboard
npm install
cp .env.local.example .env.local
npm run dev
```

Open <http://localhost:3000>. Paste your `tp_…` API key on the login
page (or use the existing key in the dev seed). The key is stored in
`localStorage`; we never proxy it to a third party.

## Architecture

- `src/lib/api.ts` — typed client for the analytics endpoints. Auth is
  `Authorization: Bearer <key>`; a `401` clears the stored key.
- `src/app/page.tsx` — main overview. Five SWR fetches in parallel.
- `src/app/login/page.tsx` — paste-your-key landing page.
- `src/components/*` — KPI cards, area/bar/pie charts, range selector.

## Build

```bash
npm run build && npm start
```

The Next config proxies `/v1/*` to `GATEWAY_URL` (default
`http://localhost:8080`). In production, set `GATEWAY_URL` to your
gateway's public URL or move the rewrite into your CDN.

## CORS

The gateway allows CORS for `http://localhost:3000` by default
(configurable in `gateway/config.yaml` under `dashboard.cors_origins`).
The rewrite avoids the need for CORS in dev; in production, set the
right origin or keep the rewrite at your edge.
