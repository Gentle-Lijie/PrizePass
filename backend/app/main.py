from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import router
from .config import get_settings
from .errors import install_error_handlers
from .wishes import ensure_placeholder_image


class SPAStaticFiles(StaticFiles):
    """前端构建产物托管：未命中的路径回落到 index.html（SPA 路由）。

    api/ 与 uploads/ 前缀不回落，保持 JSON 404 语义。
    """

    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and not path.startswith(("api", "uploads")):
                return await super().get_response("index.html", scope)
            raise


settings = get_settings()
app = FastAPI(title="PrizePass", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.public_base_url],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["Content-Type", "X-Admin-Password", "X-Redemption-Code"],
)
ensure_placeholder_image()
app.include_router(router)
app.mount("/uploads", StaticFiles(directory=settings.upload_dir, check_dir=False), name="uploads")
_dist = settings.frontend_dist_dir
if (_dist / "index.html").is_file():
    app.mount("/", SPAStaticFiles(directory=_dist, html=True), name="frontend")
install_error_handlers(app)
