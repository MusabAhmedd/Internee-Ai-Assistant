# Rasa Open Source 3.6.21 - Python 3.10 (the version range Rasa 3.6 supports).
# The official image is used so the pinned Python/TensorFlow combination is Rasa's own.
FROM rasa/rasa:3.6.21-full

# The base image runs as uid 1001; root is needed to add curl for the healthcheck.
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --chown=1001:1001 docker/rasa-entrypoint.sh /usr/local/bin/rasa-entrypoint.sh
RUN chmod +x /usr/local/bin/rasa-entrypoint.sh \
    && mkdir -p /app/models /app/tracker \
    && chown -R 1001:1001 /app/models /app/tracker

USER 1001
EXPOSE 5005

HEALTHCHECK --interval=15s --timeout=5s --start-period=240s --retries=12 \
    CMD curl -fsS http://localhost:5005/version >/dev/null || exit 1

ENTRYPOINT ["/usr/local/bin/rasa-entrypoint.sh"]
