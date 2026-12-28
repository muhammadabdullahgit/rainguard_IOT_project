# One image for every Python service; docker-compose.yml picks the command.
FROM python:3.12-slim-bookworm AS core
RUN apt-get update && apt-get install -y --no-install-recommends g++ libc6-dev && rm -rf /var/lib/apt/lists/*
COPY firmware/lib/rainguard_core/src /src
RUN g++ -O2 -std=c++11 -Wall -Wextra -Werror -shared -fPIC -static-libstdc++ -static-libgcc /src/*.cpp -o /librgcore.so

FROM python:3.12-slim-bookworm AS app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 RG_CORE_LIB=/opt/librgcore.so
WORKDIR /app
COPY services/requirements.txt services/
RUN pip install --no-cache-dir -r services/requirements.txt
COPY --from=core /librgcore.so /opt/
COPY . .
RUN useradd --uid 10001 --no-create-home app
USER app
