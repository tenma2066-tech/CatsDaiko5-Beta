# PoketSaifu（非公開リポジトリ tenma2066-tech/poketsaifu）を VPS で動かす箱。
# Node が TypeScript をそのまま動かす（サーバーは Node 標準だけ・npm の依存なし）。画面（web/dist）は Actions で組み立ててから送る。
# ビルドの文脈は /opt/poketsaifu/releases/<版>（送ってきたソース）。
FROM node:26-slim
ENV NODE_ENV=production
WORKDIR /app
COPY package.json ./
COPY shared ./shared
COPY server/src ./server/src
COPY scripts/admin.ts ./scripts/admin.ts
COPY web/dist ./web/dist
RUN mkdir -p /data && chown node:node /data
USER node
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:8080/api/health',{signal:AbortSignal.timeout(4000)}).then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", "server/src/main.ts"]
