FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE config.example.yaml ./
COPY src ./src
COPY examples/docker.yaml ./examples/docker.yaml
RUN pip install --no-cache-dir .
VOLUME ["/data"]
ENV MEMORYPATCH_CONFIG=/app/examples/docker.yaml
ENTRYPOINT ["memorypatch"]
CMD ["serve"]
