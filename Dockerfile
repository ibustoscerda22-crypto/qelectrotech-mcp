FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY qet_mcp ./qet_mcp
RUN pip install --no-cache-dir .

# La biblioteca de símbolos (~9000) se descarga e indexa al construir la imagen,
# así el servidor arranca sin depender de GitHub.
ENV QET_ELEMENTS_DIR=/opt/qelectrotech-elements \
    QET_WORKSPACE=/data \
    PORT=8080
RUN qet-mcp --prefetch && rm -rf /opt/qelectrotech-elements/.git

# /data guarda los proyectos: monta aquí un volumen persistente.
VOLUME ["/data"]
EXPOSE 8080
RUN useradd --create-home qet && mkdir -p /data && chown -R qet /data /opt/qelectrotech-elements
USER qet

# Define QET_MCP_TOKEN al desplegar: los clientes deben enviar "Authorization: Bearer <token>".
CMD ["qet-mcp", "--http"]
