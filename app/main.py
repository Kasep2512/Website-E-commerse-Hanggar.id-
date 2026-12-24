# app/main.py
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from app.routers import auth, users

app = FastAPI(title="Hanggar.id API")


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


app.include_router(auth.router)
app.include_router(users.router)
app.mount("/", StaticFiles(directory="static", html=True), name="static")