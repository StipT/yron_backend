from fastapi import APIRouter

from app.api.v1 import admin, auth, exercises, health, programs, stats, sync, users, workouts

api_router = APIRouter()
for module in (auth, users, exercises, admin, programs, workouts, stats, sync):
    api_router.include_router(module.router)

health_router = health.router
