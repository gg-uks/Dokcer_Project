# React 빌드 → nginx (빌드 컨텍스트 = 레포 루트)
FROM node:20-alpine AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# 배포용은 실제 /api 를 부른다 (frontend/.env.example 의 real 모드)
ENV VITE_API_MODE=real
RUN npm run build

# 1.27 은 지원 끝난 Alpine 3.21 위에 있어 Trivy CRITICAL(brotli · openssl) → 현재 stable 1.30 + Alpine 3.24.
# 버전 줄(1.30) · Alpine 줄(3.24)만 고정 → 같은 줄의 보안 패치는 다시 빌드할 때 따라온다
FROM nginx:1.30-alpine3.24
# 기반 이미지가 나온 뒤에 고쳐진 OS 패키지까지 반영 (Trivy 'fixed' 항목 대비)
# APK_REFRESH: CI 가 UTC 날짜를 넘긴다 → 날마다 첫 빌드는 아래 apk upgrade 를 캐시 없이 다시 실행
# (12/16 ai-monitor 1.0.9 · 1.0.10: 캐시된 옛 libcurl 이 남아 Harbor 가 pull 을 412 로 막음)
ARG APK_REFRESH
RUN apk upgrade --no-cache
COPY --from=build /src/dist /var/www/game-nuri
# 설정은 stack 의 configs 로 넣는다 (deploy/config/nginx/default.conf)
EXPOSE 80
