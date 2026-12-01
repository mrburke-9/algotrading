# Obraz aplikacji: potok danych, scheduler, paper trading, agent i dashboard
FROM python:3.12-slim

# Menedżer zależności uv (przypięta wersja = powtarzalny obraz)
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv

# Katalog aplikacji
WORKDIR /app

# uv: kompilacja do bajtkodu (szybszy start), kopiowanie plików zamiast linków, Python z obrazu zamiast pobierania
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1

# Najpierw same zależności - ta warstwa jest budowana ponownie tylko przy zmianie pyproject.toml / uv.lock
COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# Potem kod, migracje i konfiguracja (bez sekretów - te przychodzą ze zmiennych środowiskowych)
COPY src ./src
COPY migrations ./migrations
COPY config ./config

# Instalacja projektu w trybie edytowalnym: kod zostaje w /app/src, więc PROJECT_ROOT = /app (migracje i config się znajdą)
RUN uv sync --frozen --no-dev

# Środowisko wirtualne na ścieżce - polecenia python i streamlit pochodzą z niego
ENV PATH="/app/.venv/bin:$PATH"