FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
ARG INSTALL_SENTENCE_TRANSFORMERS=false
RUN --mount=type=cache,target=/root/.cache/pip if [ "$INSTALL_SENTENCE_TRANSFORMERS" = "true" ]; then \
        pip install --index-url https://download.pytorch.org/whl/cpu 'torch>=2.2' && \
        pip install -r requirements.txt; \
    else \
        sed '/^sentence-transformers/d' requirements.txt > /tmp/requirements-docker.txt && \
        pip install -r /tmp/requirements-docker.txt; \
    fi
COPY procureai ./procureai
COPY streamlit_app.py .
COPY .streamlit ./.streamlit
EXPOSE 8000 8501
CMD ["uvicorn", "procureai.api.main:app", "--host", "0.0.0.0"]


