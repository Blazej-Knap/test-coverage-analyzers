# Dwufazowy (multi-stage) obraz Docker dla aplikacji klienckiej React + Vite + TypeScript.
# Faza budowania: kontrola typów TypeScript i kompilacja paczki produkcyjnej w Node.js.
FROM node:20-alpine AS builder

WORKDIR /app

# Kopiujemy manifesty zależności jako pierwsze, aby wykorzystać cache warstw Dockera.
COPY package.json package-lock.json ./
RUN npm ci

# Kopiujemy źródła frontendu i wstrzykujemy adres backendu API do bundla Vite.
COPY . .
ARG VITE_API_URL=http://localhost:8000
ENV VITE_API_URL=${VITE_API_URL}

# Budowanie uruchamia `tsc --noEmit && vite build`, walidując jednocześnie typy TypeScript.
RUN npm run build

# Faza uruchomieniowa: lekki serwer Nginx serwujący wyłącznie statyczne zasoby (`dist/`).
FROM nginx:alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
