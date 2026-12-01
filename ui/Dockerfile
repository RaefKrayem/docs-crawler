# Build the app with Node, then serve only the built files with nginx: the final image has
# no Node, no source code and no packages.
FROM node:24.23.0-alpine AS build
WORKDIR /ui
COPY package.json package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY . .
RUN npm run build

FROM nginx:1.30.8-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /ui/dist /usr/share/nginx/html
