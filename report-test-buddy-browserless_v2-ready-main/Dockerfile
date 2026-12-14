# ---------- Build stage ----------
  FROM public.ecr.aws/docker/library/node:22-alpine AS build
  WORKDIR /app
  
  # Corporate proxies (optional build-args)
  ARG HTTP_PROXY
  ARG HTTPS_PROXY
  ARG http_proxy
  ARG https_proxy
  ARG NO_PROXY=127.0.0.1,localhost
  ARG no_proxy=127.0.0.1,localhost
  ENV HTTP_PROXY=$HTTP_PROXY \
      HTTPS_PROXY=$HTTPS_PROXY \
      http_proxy=$http_proxy \
      https_proxy=$https_proxy \
      NO_PROXY=$NO_PROXY \
      no_proxy=$no_proxy
  
  # Install deps — prefer npm when package-lock.json exists (team uses npm on this repo)
  COPY package.json package-lock.json* ./
  RUN if [ -f package-lock.json ]; then \
        npm ci --no-audit --no-fund; \
      else \
        npm install --no-audit --no-fund; \
      fi
  
  # Build-time env (Vite inlines VITE_* vars at build time)
  ARG VITE_SUPABASE_URL
  ARG VITE_SUPABASE_PUBLISHABLE_KEY
  ARG VITE_SUPABASE_PROJECT_ID
  ARG VITE_USE_LOCAL_BACKEND=true
  ARG VITE_RUN_SESSION_REFRESH=true
  # "supabase" (default, unchanged) or "rtb" (Python backend via /api/v1 on this origin).
  ARG VITE_AUTH_MODE=supabase
  # Dev-proxy target only (vite.config.ts); the browser calls relative /api/v1/...
  ARG VITE_PYTHON_API_URL=
  ENV VITE_SUPABASE_URL=$VITE_SUPABASE_URL \
      VITE_SUPABASE_PUBLISHABLE_KEY=$VITE_SUPABASE_PUBLISHABLE_KEY \
      VITE_SUPABASE_PROJECT_ID=$VITE_SUPABASE_PROJECT_ID \
      VITE_USE_LOCAL_BACKEND=$VITE_USE_LOCAL_BACKEND \
      VITE_RUN_SESSION_REFRESH=$VITE_RUN_SESSION_REFRESH \
      VITE_AUTH_MODE=$VITE_AUTH_MODE \
      VITE_PYTHON_API_URL=$VITE_PYTHON_API_URL
  
  COPY . .
  RUN npm run build
  
  # ---------- Runtime stage ----------
FROM public.ecr.aws/docker/library/nginx:1.27-alpine

# Same build arg as the build stage; picks the nginx template.
#   rtb      -> nginx.rtb.conf.template (no /functions/v1 proxy, no BACKEND_UPSTREAM, no resolver)
#   otherwise -> nginx.runtime.conf.template (unchanged Supabase/Deno behaviour)
ARG VITE_AUTH_MODE=supabase

# Read only by nginx.runtime.conf.template (Supabase mode); the rtb template never uses it.
ENV BACKEND_UPSTREAM=backend:8000
# Python API (same ECS task → localhost). Used by location /api/v1/ in both templates.
ENV API_UPSTREAM=127.0.0.1:8100

COPY nginx.runtime.conf.template nginx.rtb.conf.template /tmp/nginx-templates/
RUN set -e; mkdir -p /etc/nginx/templates; \
    if [ "$VITE_AUTH_MODE" = "rtb" ]; then t=nginx.rtb.conf.template; else t=nginx.runtime.conf.template; fi; \
    cp "/tmp/nginx-templates/$t" /etc/nginx/templates/default.conf.template; \
    rm -rf /tmp/nginx-templates; \
    echo "nginx template: $t (VITE_AUTH_MODE=$VITE_AUTH_MODE)"
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80
  HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://localhost/ || exit 1
  CMD ["nginx", "-g", "daemon off;"]
  