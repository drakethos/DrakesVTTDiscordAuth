FROM node:22-alpine
RUN apk add --no-cache python3 \
 && npm install --prefix /app --omit=dev socket.io-client@4.8.4 classic-level@3.0.0
WORKDIR /app
COPY vtt_gate.py foundry_admin.mjs seed_gatebot.mjs ./
USER 10003:10003
ENTRYPOINT ["python3", "-u", "vtt_gate.py"]
CMD ["serve"]
