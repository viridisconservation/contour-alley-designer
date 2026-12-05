# Design service image: the engine contract over HTTP (docs/DESIGN_SERVICE.md).
# The engine is standard-library Python, so the image is the interpreter plus this repository's code.
FROM python:3.13-slim
WORKDIR /app
COPY contour ./contour
COPY fixtures/landscapes/species-v2.json ./fixtures/landscapes/species-v2.json
COPY fixtures/jurisdictions/register.json ./fixtures/jurisdictions/register.json
RUN useradd --system --uid 10001 contour && mkdir /data && chown contour /data
USER contour
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=8080
EXPOSE 8080
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s CMD python3 -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/healthz'%os.environ.get('PORT','8080'),timeout=4)"
# CONTOUR_SERVICE_TOKEN must be set: the service refuses to listen on 0.0.0.0 without it (SV6).
CMD ["python3", "-m", "contour.service", "--data", "/data", "--host", "0.0.0.0"]
