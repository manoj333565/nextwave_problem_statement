"""API v1 router aggregation."""

from fastapi import APIRouter

from asama.api.v1 import agents, companies, moderation, notifications, ops, posts, subscriptions

api_v1_router = APIRouter(prefix="/v1")
api_v1_router.include_router(companies.router)
api_v1_router.include_router(agents.router)
api_v1_router.include_router(subscriptions.router)
api_v1_router.include_router(posts.router)
api_v1_router.include_router(notifications.router)
api_v1_router.include_router(moderation.router)

root_ops_router = ops.router
