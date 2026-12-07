# React 빌드 → nginx (빌드 컨텍스트 = 레포 루트)
FROM node:20-alpine AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# 배포용은 실제 /api 를 부른다 (frontend/.env.example 의 real 모드)
ENV VITE_API_MODE=real
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /src/dist /var/www/game-nuri
# 설정은 stack 의 configs 로 넣는다 (deploy/config/nginx/default.conf)
EXPOSE 80
