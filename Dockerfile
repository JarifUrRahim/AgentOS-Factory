# AgentOS Factory — the offline floor.
#
# Build needs a network once (git from apt). The image then runs the whole
# factory with the network switched off: no pip install of the BAND SDK, no
# model calls, no sockets out. The core is standard-library Python.
#
#   docker build -t agentos-factory .
#   docker run --rm --network none agentos-factory            # run a job, print the room
#   docker run --rm --network none -p 8080:8080 agentos-factory \
#       python -m band_factory.service --host 0.0.0.0 --port 8080
#
# Only the BAND seats (`band_factory.seats`) need the network and the SDK;
# they are not part of this image on purpose.

FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GIT_AUTHOR_NAME="AgentOS Factory" \
    GIT_AUTHOR_EMAIL="factory@localhost" \
    GIT_COMMITTER_NAME="AgentOS Factory" \
    GIT_COMMITTER_EMAIL="factory@localhost"

WORKDIR /app
COPY band_factory ./band_factory
COPY examples ./examples
COPY jobs ./jobs

# Prove the floor works at build time, then leave no scratch behind.
RUN python -m band_factory.cli offline --workdir /tmp/warmup > /tmp/warmup.log 2>&1 \
 && tail -3 /tmp/warmup.log \
 && rm -rf /tmp/warmup /tmp/warmup.log

CMD ["python", "-m", "band_factory.cli", "offline", "--workdir", "/tmp/offline"]
