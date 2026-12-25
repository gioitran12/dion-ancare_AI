FROM python:3.11-slim AS runtime
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM runtime AS base
COPY . .

FROM runtime AS worker
COPY requirements-worker.txt .
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.7.0 torchvision==0.22.0 && pip install --no-cache-dir -r requirements-worker.txt
COPY . .

FROM runtime AS monitor
RUN pip install --no-cache-dir websockets==15.0.1 opencv-python-headless==4.11.0.86 numpy==2.2.6
COPY . .

FROM runtime AS worker_rtm
RUN pip install --no-cache-dir opencv-python-headless==4.11.0.86 numpy==2.2.6 onnxruntime==1.21.0
COPY . .
