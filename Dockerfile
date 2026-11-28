# ---------------------------------------------------------------------------
# Backend image for the PetroLens FastAPI service.
# Build:  docker build -t petrolens .
# Run:    docker run -p 10000:10000 --env-file .env petrolens
# ---------------------------------------------------------------------------
FROM python:3.11-slim

# All following commands run from /app inside the container.
WORKDIR /app

# Copy only the dependency files first. Docker caches this layer, so editing
# source code later does not trigger a full re-install of packages.
# (requirements_backend.txt is listed because it is copied alongside; the
#  install below uses requirements.txt.)
COPY requirements_backend.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the project into the image.
COPY . .

# Default port. Hosting platforms (e.g. Render) usually override this via
# their own PORT variable, which the CMD below respects.
ENV PORT=10000
EXPOSE 10000

# Start the API. 0.0.0.0 is required inside a container so the port is
# reachable from outside; ${PORT:-10000} falls back to 10000 if PORT is unset.
CMD uvicorn main:app --host 0.0.0.0 --port ${PORT:-10000}
