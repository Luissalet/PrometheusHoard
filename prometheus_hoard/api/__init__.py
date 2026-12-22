from .agent import router as agent_router
from .desktop import router as desktop_router
from .house import router as house_router
from .router import router as request_router
from .ui import router as ui_router
from .workshop import router as workshop_router

ROUTERS = [agent_router, desktop_router, house_router, request_router, ui_router, workshop_router]
