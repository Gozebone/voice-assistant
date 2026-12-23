ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

ARG TYPST_VERSION=0.15.1
ENV PYTHONUNBUFFERED=1
WORKDIR /app

RUN TYPST_VERSION=${TYPST_VERSION} python - <<'PY'
import io
import os
import tarfile
import urllib.request

version = os.environ.get("TYPST_VERSION", "0.15.1")
url = (
    f"https://github.com/typst/typst/releases/download/"
    f"v{version}/typst-x86_64-unknown-linux-musl.tar.xz"
)
print(f"Downloading Typst {version} from {url}", flush=True)
with urllib.request.urlopen(url, timeout=180) as response:
    data = response.read()
with tarfile.open(fileobj=io.BytesIO(data), mode="r:xz") as archive:
    member = next(
        (m for m in archive.getmembers() if m.isfile() and m.name.endswith("/typst")),
        None,
    )
    if member is None:
        raise RuntimeError("typst binary not found in archive")
    target = "/usr/local/bin/typst"
    with archive.extractfile(member) as source, open(target, "wb") as dest:
        dest.write(source.read())
os.chmod(target, 0o755)
PY
RUN typst --version

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app.py /app/app.py
COPY presentation_mcp /app/presentation_mcp
COPY packages /app/packages

EXPOSE 8600
CMD ["python", "app.py"]
