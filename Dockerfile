# استفاده از پایتون نسخه 3.10
FROM python:3.10-slim

# نصب Node.js برای بیلد کردن فرانت‌اند
RUN apt-get update && apt-get install -y nodejs npm

# تنظیم دایرکتوری کاری
WORKDIR /app

# کپی فایل‌های فرانت‌اند و نصب پکیج‌ها
COPY frontend/package*.json ./frontend/
RUN cd frontend && npm install

# کپی کل پروژه
COPY . .

# بیلد کردن فرانت‌اند
RUN cd frontend && npm run build

# نصب پکیج‌های پایتون
RUN pip install --no-cache-dir -r backend/requirements.txt uvicorn

# اجرای برنامه
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "7860"]