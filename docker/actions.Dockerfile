# Rasa SDK action server - Python 3.10, matching the Rasa 3.6 runtime.
FROM rasa/rasa-sdk:3.6.2

WORKDIR /app
COPY --chown=1001:1001 rasa/actions /app/actions

USER 1001
EXPOSE 5055

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=8 \
    CMD python -c "import socket;socket.create_connection(('localhost',5055),3)" || exit 1
