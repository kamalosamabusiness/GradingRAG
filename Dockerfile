# Use a lightweight Python image
FROM python:3.11-slim

# Set the working directory
WORKDIR /app

# Copy the app files into the container
COPY Chatbot.py /app/Chatbot.py

# Install dependencies
RUN pip install --no-cache-dir streamlit pandas ollama openpyxl

# Expose the default Streamlit port
EXPOSE 8501

# Run the application
CMD ["streamlit", "run", "Chatbot.py", "--server.port=8501", "--server.address=0.0.0.0"]