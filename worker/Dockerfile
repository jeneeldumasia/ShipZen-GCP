FROM mirror.gcr.io/library/python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends git curl wget tar && rm -rf /var/lib/apt/lists/*
# crane is checked against the SHA-256 the release publishes (checksums.txt).
# v0.19.1 was built with Go 1.21 and docker v24, which Trivy flags CRITICAL.
ARG CRANE_VERSION=v0.22.1
RUN base=https://github.com/google/go-containerregistry/releases/download/${CRANE_VERSION} \
    && curl -fsSL "$base/go-containerregistry_Linux_x86_64.tar.gz" -o go-containerregistry_Linux_x86_64.tar.gz \
    && curl -fsSL "$base/checksums.txt" -o checksums.txt \
    && grep ' go-containerregistry_Linux_x86_64.tar.gz$' checksums.txt | sha256sum -c - \
    && tar -zxf go-containerregistry_Linux_x86_64.tar.gz crane \
    && mv crane /usr/local/bin/ \
    && rm go-containerregistry_Linux_x86_64.tar.gz checksums.txt

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# Create non-root user matching Kubernetes runAsUser: 1000
RUN groupadd -r appgroup && useradd -r -g appgroup -u 1000 appuser
USER appuser

CMD ["python", "main.py"]
