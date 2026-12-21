FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY auto_charge ./auto_charge
RUN pip install --no-cache-dir .

# config.yaml and the Volkswagen token file live in /data
WORKDIR /data
VOLUME ["/data"]
ENTRYPOINT ["auto-charge"]
CMD ["run", "--config", "/data/config.yaml"]
