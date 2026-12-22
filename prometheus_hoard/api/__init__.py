from .desktop import router as desktop_router
from .house import router as house_router
from .modelq import router as modelq_router
from .router import router as request_router
from .ui import router as ui_router
from .workshop import router as workshop_router

ROUTERS = [desktop_router, house_router, modelq_router, request_router, ui_router, workshop_router]       # the agent routes are built with the app's proposals (main.py)
