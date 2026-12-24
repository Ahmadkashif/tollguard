# Two stages of one file. "drill" is small and holds the registrar, the drill and the front.
# "agent" adds what P18 needs to hear and to speak. No code, no models and no secrets are copied in: they are mounted read-only.
FROM python:3.12-slim@sha256:c0f2c86bffc717a7b42cb53ff6022ff5f51f25f355ef496fca4b06b316e78fcd AS drill
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/work/p20
COPY requirements-drill.txt /tmp/
RUN pip install --no-cache-dir --no-deps -r /tmp/requirements-drill.txt && pip check
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin toll
USER toll
WORKDIR /work/p20

# The CPU build of torch comes from its own index. P16's speech detector and P10's search use it.
FROM drill AS agent
USER root
COPY requirements-agent.txt /tmp/
# Torch has a layer of its own, so a slow network doesn't start the largest download again.
RUN grep "^torch==" /tmp/requirements-agent.txt > /tmp/torch.txt && pip install --no-cache-dir --no-deps --timeout 120 --retries 10 --index-url https://download.pytorch.org/whl/cpu -r /tmp/torch.txt
RUN pip install --no-cache-dir --no-deps --timeout 120 --retries 10 --extra-index-url https://download.pytorch.org/whl/cpu -r /tmp/requirements-agent.txt && pip check
ENV ORT_DISABLE_TELEMETRY=1 HF_HUB_OFFLINE=1 IN_CONTAINER=1 PYTHONPATH=/work/p20:/work/p18:/work/p16:/work/p10:/work/p03:/work/p01
USER toll
