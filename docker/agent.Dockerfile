# Two stages of one file. "drill" is small and holds the registrar, the drill and the front.
# "agent" adds what P18 needs to hear and to speak. No code, no models and no secrets are copied in: they are mounted read-only.
FROM python:3.12-slim@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd AS drill
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/work/p20
COPY requirements-drill.txt /tmp/
RUN pip install --no-cache-dir --no-deps -r /tmp/requirements-drill.txt && pip check
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin toll
USER toll
WORKDIR /work/p20
