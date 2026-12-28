# Backened/Dockerfile
FROM python:3.11-slim

# Prevent Python from writing pyc files and buffering stdout
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first (this caches them to speed up future builds)
# Use requirements-docker.txt which excludes Windows-only packages
COPY requirements-docker.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the backend code
COPY . /app/

EXPOSE 8000

# Apply migrations, then serve the WSGI app with gunicorn
CMD ["bash", "-c", "python manage.py migrate && gunicorn printer.wsgi:application --bind 0.0.0.0:8000 --workers 3"]