@echo off
cd /d "%~dp0"
start "Yeoyu Django API" cmd /k python services\backend\manage.py runserver 127.0.0.1:8000
cd /d "%~dp0services\frontend"
npm run dev
