FROM python:3.12-slim
LABEL org.opencontainers.image.title="Hardware Agent Forge" \
      org.opencontainers.image.description="Conversational hardware, firmware and host agent workflow"
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 FORGE_HOME=/data
WORKDIR /app
RUN groupadd --gid 10001 forge && useradd --uid 10001 --gid forge --create-home forge \
    && mkdir /data && chown forge:forge /data
COPY --chown=forge:forge examples/ /app/examples/
COPY --chown=forge:forge forge/ /app/forge/
COPY --chown=forge:forge packaging/defaults/ /app/config/
COPY --chown=forge:forge skills/ /app/skills/
COPY --chown=forge:forge workflows/ /app/workflows/
COPY --chown=forge:forge web/ /app/web/
COPY --chown=forge:forge projects/demo/ /app/projects/demo/
USER forge
VOLUME ["/data"]
ENTRYPOINT ["python", "-m", "forge"]
CMD ["chat"]
