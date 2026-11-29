# チンチロ オンライン対戦サーバー（依存ゼロ・最小構成）。画面はお店のアプリが /chinchiro/ で返すので、ここは WebSocket だけ。
# サイの物理演算は画面と同じ src/physics.js を使う。データは保存しない（部屋はメモリの中だけ）。
FROM node:20-alpine

WORKDIR /app

COPY server.js ./
COPY src/physics.js ./src/

ENV NODE_ENV=production
ENV PORT=8080
EXPOSE 8080

# 一般ユーザで実行（root のまま動かさない）
USER node

CMD ["node", "server.js"]
