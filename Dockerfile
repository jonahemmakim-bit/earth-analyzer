# Earth Analyzer, public web version. Runs on Render's free tier (see PUBLISHING.md) or any Docker host.
# Needs EE_SERVICE_ACCOUNT_KEY (a secret: Google service-account key JSON). On Google Cloud Run it can use
# the service's own account instead.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    EARTH_ANALYZER_PUBLIC=1 \
    HOST=0.0.0.0

# A non-root user (Hugging Face Spaces require user id 1000).
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH
WORKDIR /home/user/site

COPY --chown=user requirements.txt .
RUN pip install --user -r requirements.txt
COPY --chown=user app ./app

EXPOSE 7860
CMD ["python", "app/server.py"]
