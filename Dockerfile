FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN mkdir /state && chown 10001:10001 /state && chmod 700 /state
COPY Liberator.html /app/
COPY docker/setup.html docker/setup_server.py /app/
USER 10001:10001
EXPOSE 4471
ENTRYPOINT ["python", "/app/setup_server.py"]
CMD ["--container", "--state", "/state"]
