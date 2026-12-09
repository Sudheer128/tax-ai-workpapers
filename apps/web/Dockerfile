# Web image (Next.js production server). Build from the repo root: docker build -f apps/web/Dockerfile .
# The browser calls the API on the same origin (/v1/*): the reverse proxy in front routes it to the API, so
# NEXT_PUBLIC_API_URL is "same-origin" (see src/lib/api.ts).
FROM node:22-alpine AS build
WORKDIR /app
COPY packages/shared-ts /app/packages/shared-ts
COPY apps/web/package.json apps/web/package-lock.json /app/apps/web/
WORKDIR /app/apps/web
RUN npm ci --no-audit --no-fund
COPY apps/web /app/apps/web
ARG NEXT_PUBLIC_API_URL=same-origin
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL NEXT_TELEMETRY_DISABLED=1
# No "npm prune --omit=dev": next start loads next.config.ts, which needs the typescript dev dependency.
RUN npm run build

FROM node:22-alpine
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
WORKDIR /app/apps/web
COPY --from=build /app/packages/shared-ts /app/packages/shared-ts
COPY --from=build /app/apps/web /app/apps/web
USER node
EXPOSE 3000
CMD ["npx", "next", "start", "-p", "3000"]
