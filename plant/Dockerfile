# L0 — "planta": emulador dos sensores (ADXL345, SCT-013, INMP441) e das máquinas.
# Só as dependências ficam na imagem; o código (sim/) é montado do projeto,
# então editar o simulador não exige reconstruir.
FROM python:3.12-slim
RUN pip install --no-cache-dir "numpy>=1.26" "scipy>=1.11" "pandas>=2.0" "pyserial>=3.5"   # pandas: leitura dos CSV do MaFaulDa
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /work
ENTRYPOINT ["python", "-m", "sim.feeder"]
